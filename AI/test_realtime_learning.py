"""Tests for real-time hearing, parallel channels, priority wire, and /learn full."""
import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from AI import Lumo
from channels import BodyChannels, PriorityWire, PRI_STOP, PRI_STATE
from companion import Memory, Note, Plan
from hearing import Hearing
from trainer import AutoLearner, Scenario, evaluate_plan
from test_lumo import state, plan


class HearingTests(unittest.TestCase):
    def test_baseline_clap_and_rhythm(self):
        h = Hearing(spike_cooldown=0.5, sustained_cooldown=2.0)
        # Warm up baseline around ~8
        for i in range(6):
            ev = h.observe(8, speaking=False, now=1.0 + i * 0.1)
            self.assertIsNone(ev)
        self.assertLess(abs(h.baseline - 8.0), 1.5)
        self.assertEqual(h.snapshot()["environment"], "quiet")

        # Sudden clap triggers immediately and doesn't corrupt baseline
        ev1 = h.observe(180, speaking=False, now=2.0)
        self.assertIsNotNone(ev1)
        self.assertEqual(ev1.pattern, "clap")
        self.assertLess(h.baseline, 15.0)
        self.assertEqual(h.snapshot()["spikes_10s"], 1)

        # Second clap within 3s becomes rhythm
        h.observe(9, speaking=False, now=2.4)
        ev2 = h.observe(195, speaking=False, now=2.8)
        self.assertIsNotNone(ev2)
        self.assertEqual(ev2.pattern, "rhythm")
        self.assertEqual(ev2.spikes_10s, 2)

    def test_self_sound_masking_and_override(self):
        h = Hearing(spike_cooldown=0.1)
        for i in range(5):
            h.observe(10, speaking=False, now=1.0 + i * 0.1)

        # Normal buzzer self-noise (~120) must be masked and not shift baseline
        ev = h.observe(120, speaking=True, now=2.0, sound_end=2.5)
        self.assertIsNone(ev)
        self.assertTrue(h.snapshot()["self_sound"])
        self.assertLess(abs(h.baseline - 10.0), 1.0)

        # Very loud external bang (> 220) breaks through even while speaking
        ev_loud = h.observe(360, speaking=True, now=2.2, sound_end=2.5)
        self.assertIsNotNone(ev_loud)

    def test_sustained_noise(self):
        h = Hearing(spike_cooldown=0.5, sustained_cooldown=1.0)
        for i in range(5):
            h.observe(5, speaking=False, now=1.0 + i * 0.1)
        ev = None
        for i in range(18):
            ev = h.observe(32, speaking=False, now=2.0 + i * 0.1) or ev
        self.assertIsNotNone(ev)
        self.assertEqual(ev.pattern, "sustained")
        self.assertGreater(h.snapshot()["noise_duration"], 1.0)


class ParallelChannelTests(unittest.IsolatedAsyncioTestCase):
    async def test_priority_wire_preempts_state(self):
        order = []
        gate = asyncio.Event()

        class SlowTransport:
            async def send(self, cmd):
                order.append(cmd["device"])
                if len(order) == 1:
                    await gate.wait()
                return "OK"

        wire = PriorityWire(SlowTransport())
        wire.start()
        try:
            t1 = asyncio.create_task(wire.send({"device": "rgb", "red": 1, "green": 2, "blue": 3}))
            await asyncio.sleep(0.01)
            t_state = asyncio.create_task(wire.send({"device": "state"}, priority=PRI_STATE))
            t_stop = asyncio.create_task(wire.send({"device": "stop"}, priority=PRI_STOP))
            await asyncio.sleep(0.01)
            gate.set()
            await asyncio.gather(t1, t_state, t_stop)
            self.assertEqual(order, ["rgb", "stop", "state"])
        finally:
            await wire.close()

    async def test_rgb_lcd_buzzer_overlap_in_parallel(self):
        events = []
        t0 = time.monotonic()

        class RecorderWire:
            async def send(self, cmd):
                events.append((round(time.monotonic() - t0, 3), cmd["device"]))
                await asyncio.sleep(0.005)
                return "OK"

        gen = [1]
        channels = BodyChannels(
            wire=RecorderWire(),
            is_active=lambda: True,
            get_generation=lambda: gen[0],
            on_error=lambda c, e: None,
            page_seconds=0.06,
        )
        p = Plan(
            mood="playful", intent="parallel test",
            reply="First page text here and second page text",
            rgb=[10, 40, 80],
            notes=[Note(hz=440, duration=80, gap_ms=20), Note(hz=660, duration=80, gap_ms=0)],
            mode="awake", goal="", next_check_seconds=60,
        )
        ok = await channels.execute_parallel(p, silent=False, version=1)
        self.assertTrue(ok)
        elapsed = time.monotonic() - t0
        # Sequentially: 200ms buzzer + 60ms page = ~260ms+; in parallel: max(180ms, 60ms) < 230ms
        # Even stronger: the 2nd LCD page fires BEFORE the 2nd buzzer note ends!
        lcd_times = [t for t, d in events if d == "lcd"]
        buz_times = [t for t, d in events if d == "buzzer"]
        rgb_times = [t for t, d in events if d == "rgb"]
        self.assertEqual(len(rgb_times), 1)
        self.assertGreaterEqual(len(lcd_times), 2)
        self.assertEqual(len(buz_times), 2)
        # RGB, LCD page 1, and Buzzer note 1 all start within ~30ms of each other!
        self.assertLess(max(rgb_times[0], lcd_times[0], buz_times[0]), 0.05)
        # LCD page 2 appears BEFORE the second buzzer note starts (~100ms)!
        self.assertLess(lcd_times[1], buz_times[1] + 0.02)
        self.assertLess(elapsed, 0.35)

    async def test_thinking_glow_runs_concurrently_during_slow_brain(self):
        sent = []
        mem = Memory(":memory:")
        self.addCleanup(mem.db.close)

        class MockWire:
            async def send(self, cmd):
                sent.append(cmd)
                return "OK"

        async def slow_decide(snapshot):
            # Verify hearing data is passed into Brain snapshot!
            self.assertIn("hearing", snapshot)
            await asyncio.sleep(0.16)
            return Plan(
                mood="curious", intent="done", reply="Hi!", rgb=[0, 120, 60],
                notes=[], mode="awake", goal="", next_check_seconds=60,
            )

        brain = AsyncMock()
        brain.decide.side_effect = slow_decide
        pet = Lumo(MockWire(), mem, brain, live_effects=True)
        pet.observe(state())
        # Lower grace period via monkeypatch on channels.start_thinking call
        orig_start = pet.channels.start_thinking
        pet.channels.start_thinking = lambda mood, ver, show_lcd=False: orig_start(
            mood, ver, show_lcd=show_lcd, grace=0.02, step_interval=0.04
        )
        await pet.act("user", "привіт", None)
        rgb_cmds = [c for c in sent if c["device"] == "rgb"]
        # At least 1 ambient thinking glow + 1 final target color!
        self.assertGreaterEqual(len(rgb_cmds), 2)
        self.assertEqual([rgb_cmds[-1]["red"], rgb_cmds[-1]["green"], rgb_cmds[-1]["blue"]], [0, 120, 60])

    async def test_interrupt_aborts_melody_immediately(self):
        sent = []

        class MockWire:
            async def send(self, cmd):
                sent.append(cmd)
                return "OK"

        gen = [1]
        channels = BodyChannels(
            wire=MockWire(), is_active=lambda: True, get_generation=lambda: gen[0],
            on_error=lambda c, e: None,
        )
        p = Plan(
            mood="happy", intent="long tune", reply="", rgb=[],
            notes=[Note(hz=440, duration=500, gap_ms=100), Note(hz=550, duration=500, gap_ms=0)],
            mode="awake", goal="", next_check_seconds=60,
        )

        async def bump():
            await asyncio.sleep(0.06)
            gen[0] += 1

        t0 = time.monotonic()
        ok, _ = await asyncio.gather(channels.execute_parallel(p, False, 1), bump())
        self.assertFalse(ok)
        self.assertLess(time.monotonic() - t0, 0.25)
        self.assertEqual(len(sent), 1)  # Second note never sent!


class AutoLearnerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.mem = Memory(self.root / "test.db")
        self.addCleanup(self.mem.db.close)
        self.wire = AsyncMock()
        self.brain = AsyncMock()
        self.pet = Lumo(self.wire, self.mem, self.brain)
        self.pet.observe(state())
        self.learner = self.pet.learner

    def test_evaluator_catches_defects(self):
        # 1. Echo & unchanged color
        sc = Scenario(
            category="change_color",
            snapshot=dict(event="user", text="Зміни колір", body=dict(state(), rgb=[255, 0, 0]), mind=dict(muted=False)),
            expect={"not_rgb": [255, 0, 0]},
        )
        bad = Plan(mood="calm", intent="same", reply="Зміни колір", rgb=[255, 0, 0],
                   notes=[Note(hz=440, duration=100, gap_ms=0)], mode="awake", goal="", next_check_seconds=60)
        res = evaluate_plan(sc, bad)
        self.assertFalse(res.passed)
        self.assertGreaterEqual(len(res.issues), 3)

        good = Plan(mood="calm", intent="switch color", reply="Okey!", rgb=[0, 120, 220],
                    notes=[], mode="awake", goal="", next_check_seconds=60)
        res_ok = evaluate_plan(sc, good)
        self.assertTrue(res_ok.passed)
        self.assertEqual(res_ok.score, 1.0)

        # 2. Quiet obedience violation
        sc_q = Scenario(
            category="quiet_obedience",
            snapshot=dict(event="user", text="Тихо", body=state(), mind=dict(muted=False)),
            expect={"want_quiet_mode": True},
        )
        loud = Plan(mood="calm", intent="beep", reply="Shh", rgb=[],
                    notes=[Note(hz=440, duration=100, gap_ms=0)], mode="awake", goal="", next_check_seconds=60)
        self.assertFalse(evaluate_plan(sc_q, loud).passed)

        # 3. Melody needs varied pitches
        sc_m = Scenario(
            category="melody_creativity",
            snapshot=dict(event="user", text="Play a tune", body=state(), mind=dict(muted=False)),
        )
        flat = Plan(mood="playful", intent="tune", reply=":D", rgb=[],
                    notes=[Note(hz=440, duration=80, gap_ms=20), Note(hz=440, duration=80, gap_ms=0)],
                    mode="awake", goal="", next_check_seconds=60)
        self.assertFalse(evaluate_plan(sc_m, flat).passed)

    async def test_trial_and_error_retry_learns_and_isolates_verified(self):
        # Attempt 1 fails (same color + unsolicited note), attempt 2 fixes after hint!
        calls = []

        async def mock_decide(snapshot, retry_hints=None, temperature=None):
            calls.append(dict(hints=retry_hints, temp=temperature))
            if len(calls) == 1:
                return Plan(mood="calm", intent="bad", reply="", rgb=[255, 0, 0],
                            notes=[Note(hz=440, duration=100, gap_ms=0)],
                            mode="awake", goal="", next_check_seconds=60)
            return Plan(mood="calm", intent="fixed", reply="^_^", rgb=[0, 180, 120],
                        notes=[], mode="awake", goal="", next_check_seconds=60)

        self.brain.decide.side_effect = mock_decide
        # Force pick_category to return change_color
        self.learner.pick_category = lambda: "change_color"
        # Ensure scenario has body rgb [255, 0, 0]
        import trainer as tr
        orig_build = tr.build_scenario
        def fixed_build(cat, rng, pool=None):
            sc = orig_build(cat, rng, pool)
            sc.snapshot["body"]["rgb"] = [255, 0, 0]
            return sc
        tr.build_scenario = fixed_build
        try:
            outcome = await self.learner.run_cognitive_trial(max_attempts=3)
        finally:
            tr.build_scenario = orig_build

        self.assertFalse(outcome["first_pass"])
        self.assertTrue(outcome["passed"])
        self.assertEqual(outcome["attempts"], 2)
        self.assertTrue(calls[1]["hints"])  # Model received exact failure feedback!
        self.assertGreater(calls[1]["temp"], calls[0]["temp"])

        # Exported to self_learned.jsonl, NOT verified.jsonl!
        self.learner.export_self_skills()
        self.pet.learning.reflect()
        self_rows = (self.root / "data/self_learned.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(self_rows), 1)
        verified_file = self.root / "data/verified.jsonl"
        self.assertTrue(not verified_file.exists() or verified_file.stat().st_size == 0)

        # Self-learned skill is immediately recalled by Learning.retrieve_self_skill!
        recalled = self.pet.learning.retrieve_self_skill("Поміняй колір", None, state())
        self.assertIsNotNone(recalled)

    def test_bandit_quiet_mutation_and_ban(self):
        # Quiet mode never selects notes
        for _ in range(12):
            arm, p = self.learner.choose_hardware_trial(self.pet.mind, allow_sound=False)
            self.assertFalse(p.notes)
            self.learner.record_hardware_outcome(arm, ok=True)

        # Negative user feedback bans an arm permanently
        arm, _ = self.learner.choose_hardware_trial(self.pet.mind, allow_sound=True)
        self.learner.apply_user_feedback(arm, -1)
        for _ in range(15):
            picked, _ = self.learner.choose_hardware_trial(self.pet.mind, allow_sound=True)
            self.assertNotEqual(picked, arm)

    def test_console_commands_and_status(self):
        msg = self.pet.handle_command("/learn full")
        self.assertTrue(self.learner.active)
        self.assertEqual(self.learner.mode, "full")
        self.assertIn("ПОВНЕ", msg)

        status = self.pet.handle_command("/learn status")
        self.assertIn("Автономне Навчання (full)", status)
        self.assertIn("Слух:", status)

        hear = self.pet.handle_command("/hear")
        self.assertIn("Слух:", hear)

        stop_msg = self.pet.handle_command("/learn stop")
        self.assertFalse(self.learner.active)
        self.assertIn("зупинено", stop_msg)

    async def test_learn_loop_respects_physical_off(self):
        self.pet.observe(state(active=False))
        self.pet.handle_command("/learn fast")
        self.brain.decide.return_value = Plan(
            mood="calm", intent="ok", reply="Hi", rgb=[0, 120, 200],
            notes=[], mode="awake", goal="", next_check_seconds=60,
        )
        task = asyncio.create_task(self.pet.learn_loop())
        try:
            await asyncio.sleep(0.12)
        finally:
            self.pet.handle_command("/learn stop")
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        # While physically disabled, ZERO commands may touch the Arduino wire!
        self.wire.send.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
