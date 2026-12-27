"""Lumo real-time multi-channel runtime with continuous hearing and /learn full."""
import asyncio
import contextlib
import logging
import os
import sys
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from body import parse_state
from channels import BodyChannels, PriorityWire, PRI_STOP
from companion import has_words, Brain, Memory, Mind, ROOT, QUIET, RESUME, commands, delay_for
from hearing import Hearing
from learning import Learning, rating, adjust
from trainer import AutoLearner
from initiative import Initiative
from monitor import summary, stamp

clock = time.monotonic
logging.disable(logging.INFO)


def error(message):
    print(f"\n[Lumo] {message}", file=sys.stderr)


def info(message):
    print(f"\n[Lumo] {message}")


class SerialClient:
    def __init__(self, session):
        self.session = session
        self.lock = asyncio.Lock()

    async def send(self, command):
        async with self.lock:
            async with asyncio.timeout(7):
                result = await self.session.call_tool("arduino", arguments={"command": command})
                raw = "\n".join(x.text for x in result.content if x.type == "text").strip()
                if getattr(result, "is_error", False) or raw.startswith("ERR"):
                    raise ConnectionError(raw or "MCP error")
                if command["device"] == "state":
                    return parse_state(raw)
                if raw != "OK":
                    raise ConnectionError("Missing OK")


class Lumo:
    def __init__(self, wire, memory, brain, live_effects: bool = False):
        self.wire, self.memory, self.brain = wire, memory, brain
        self.live_effects = live_effects
        self.mind = Mind(memory)
        self.social = Initiative(memory)
        self.learning = Learning(memory)
        self.hearing = Hearing()
        self.learner = AutoLearner(memory, brain, self.learning)
        self.monitor = self.learner.monitor

        self.body = None
        self.generation = 0
        self.changed = asyncio.Event()
        self.user = None
        self.signal = None
        self.pending_hearing = None
        self.next_check = clock() + 30
        self.retry = self.sound_end = 0
        self.fault = None
        self.busy = False
        self.last_hw_arm = None
        self.training_output = False
        self.starting_chat = False
        self.session = 0

        self.channels = BodyChannels(
            wire=self.wire,
            is_active=lambda: self.active,
            get_generation=lambda: self.generation,
            on_error=self._on_channel_error,
            on_ack=self._on_channel_ack,
            on_sound_start=self._on_sound_start,
            on_lcd_first=self._on_lcd_first,
        )

    @property
    def active(self):
        return bool(self.body and self.body["active"])

    def _on_channel_error(self, cmd, exc):
        self.memory.log("failed", cmd)
        self.offline(exc)

    def _on_channel_ack(self, cmd, intent):
        event = dict(command=cmd, intent=intent, at=time.time())
        self.memory.log("ack", event)
        if cmd["device"] == "buzzer":
            self.memory.put("last_sound", event)

    def _on_sound_start(self, cmd):
        self.sound_end = clock() + cmd["duration"] / 1000.0

    def _on_lcd_first(self, task_id):
        self.memory.finish(task_id)
        self.retry = 0

    def interrupt(self):
        self.generation += 1
        if isinstance(self.wire, PriorityWire):
            self.wire.epoch += 1
        self.signal = None
        self.pending_hearing = None
        self.changed.set()

    def offline(self, exc):
        if self.body is not None:
            self.interrupt()
            self.user = None
        self.body = None
        self.channels.last_rgb = None
        if str(exc) != self.fault:
            self.fault = str(exc)
            error(self.fault or type(exc).__name__)

    async def poll(self):
        """Real-time ear & body polling (target 20 Hz while active)."""
        while True:
            started = clock()
            try:
                state = await self.wire.send({"device": "state"})
                self.observe(state)
                self.fault = None
            except Exception as exc:
                self.offline(exc)
            await asyncio.sleep(max(.005, .05 - (clock()-started)) if self.active else 1.0 if self.body else 3.5)

    def observe(self, state):
        old = self.body
        self.body = state
        now = clock()
        if not old or old["active"] != state["active"] or old["uptime"] > state["uptime"]:
            self.interrupt()
            self.user = None
            self.hearing.reset()
            self.social.reset()
            self.channels.last_rgb = None
            self.learning.target = None
            self.next_check = now + 90
            self.social.remember(self.mind)
            if self.live_effects and state["active"] and self.social.mode == "active":
                self.signal = "initiative"
            self.memory.log("power", state["active"])
            return
        if not self.active:
            return
        if old["lastInteraction"] != state["lastInteraction"]:
            if state.get("feedback"):
                self.feedback(state["feedback"], "button")
            else:
                self.signal = "button"
            self.changed.set()

        # Continuous real-time hearing — works even while thinking or speaking!
        speaking = bool(state["speaking"] or self.channels.playing_sound)
        h_event = self.hearing.observe(state["soundLevel"], speaking=speaking, now=now, sound_end=self.sound_end)
        if h_event is not None:
            self.mind.change(curiosity=15, attention=20)
            self.pending_hearing = h_event
            if self.live_effects and not self.training_output and not self.mind.muted and not self.mind.sleeping:
                # Instant non-blocking RGB ear reflex while Brain wakes up.
                reflex = [0, 95, 130] if h_event.pattern in ("clap", "rhythm") else [70, 55, 0]
                self.channels.flash_reflex(reflex, state.get("rgb"), self.generation)
            if self.signal in (None, "initiative"):
                self.signal = "noise"
                self.changed.set()

    def feedback(self, value, source):
        if self.learning.vote(value, source):
            self.learner.apply_user_feedback(self.last_hw_arm, value)
            self.mind.change(happiness=5 * value)
            self.next_check = clock() + 90
            self.mind.save()
            return True
        return False

    def handle_command(self, text: str) -> str | None:
        """Handle local console slash-commands. Returns response string if handled."""
        cmd = " ".join(text.casefold().split())
        if cmd in ("/social active", "/social normal", "/social off"):
            self.social.set_mode(cmd.split()[1])
            if self.starting_chat:
                self.interrupt()
            return "Ініціатива Lumo — " + self.social.mode
        if cmd in ("/stats", "/learn stats"):
            return "\n".join(self.monitor.lines(self)) + "\n" + self.monitor.totals()
        if cmd in ("/history", "/learn history"):
            return self.monitor.history()
        if cmd in ("/live", "/live on", "/live off", "/live auto"):
            self.monitor.visible = None if cmd == "/live auto" else cmd != "/live off"
            return "Панель автоматична" if self.monitor.visible is None else ("Панель увімкнено" if self.monitor.visible else "Панель приховано")
        if cmd in ("/learn", "/learn full", "/learn quiet", "/learn full quiet",
                   "/learn fast", "/learn turbo", "/learn stop"):
            self.session += 1
            if self.training_output:
                self.interrupt()
        if cmd in ("/learn", "/learn full"):
            self.changed.set()
            return self.learner.start("full")
        if cmd in ("/learn quiet", "/learn full quiet"):
            self.changed.set()
            return self.learner.start("quiet")
        if cmd in ("/learn fast", "/learn turbo"):
            self.changed.set()
            return self.learner.start("fast")
        if cmd == "/learn stop":
            self.changed.set()
            return self.learner.stop()
        if cmd == "/learn status":
            return self.learner.status(self.hearing.format_status()) + ("" if self.active else "\nПауза: немає активного state")
        if cmd == "/hear":
            return self.hearing.format_status()
        return None

    async def input(self):
        while True:
            try:
                text = (await self.monitor.read(self)).strip()
            except EOFError:
                return
            if text.casefold() == "exit":
                return
            if not text:
                continue
            if len(text) > 500:
                error("Максимум 500 символів")
                continue
            if text in ("+", "-"):
                if not self.active or not self.feedback(rating(text), "explicit"):
                    error("Немає завершеної дії без оцінки за останні 90 с")
                continue
            if text in ("/trials off", "/trials on", "/trials sound"):
                self.memory.put("trials", text != "/trials off")
                self.memory.put("trial_sound", text == "/trials sound")
                self.interrupt()
                continue
            if text.startswith("/"):
                stopping = self.training_output and text.strip().lower() in ("/learn stop", "/learn quiet", "/learn full quiet")
                reply = self.handle_command(text)
                if stopping and self.active:
                    try:
                        await self.wire.send({"device": "stop"})
                    except Exception as exc:
                        self.offline(exc)
                if reply is not None:
                    info(reply)
                    continue
            if self.active and rating(text):
                self.feedback(rating(text), "text")
            self.learning.target = None
            self.interrupt()
            if QUIET.search(text):
                self.mind.muted = True
                self.mind.save()
                if self.learner.active and self.learner.allow_sound:
                    self.learner.mode = "quiet"
            elif RESUME.fullmatch(text):
                self.mind.muted = False
                self.mind.save()
            if not self.active:
                error("Тіло вимкнене або немає підтвердженого state")
                continue
            self.user = None
            if QUIET.search(text) or self.body["speaking"] or self.channels.playing_sound or clock() < self.sound_end:
                try:
                    await self.channels.stop_background()
                    if isinstance(self.wire, PriorityWire):
                        await self.wire.send({"device": "stop"}, priority=PRI_STOP)
                    else:
                        await self.wire.send({"device": "stop"})
                except Exception as exc:
                    self.offline(exc)
                    continue
            if not self.active:
                continue
            self.social.reply()
            self.learning.learn_fact(text)
            delay = delay_for(text)
            if delay:
                self.memory.schedule(text, delay)
            self.mind.sleeping = False
            self.mind.last_user = time.time()
            self.mind.change(boredom=-30, attention=40, social_desire=-20, happiness=3)
            self.next_check = clock() + 60
            self.user = ("scheduled" if delay else "user", text, None)
            self.changed.set()

    async def tick(self):
        last = saved = clock()
        while True:
            await asyncio.sleep(1)
            now = clock()
            if self.active:
                self.mind.tick(now - last)
                if (self.social.allowed(self.mind) and self.social.changed(self.mind)) or now >= self.next_check or (now >= self.retry and self.memory.due()):
                    self.changed.set()
            last = now
            if self.learning.dirty and (self.mind.sleeping or not self.busy):
                try:
                    self.learning.reflect()
                except OSError as exc:
                    error(str(exc))
                    self.learning.dirty = False
            if now - saved >= 60:
                self.mind.save()
                if self.learner.active:
                    self.learner.export_self_skills()
                saved = now

    async def learn_loop(self):
        """Dedicated background worker for /learn full intensive self-learning."""
        while True:
            if not self.learner.active:
                await asyncio.sleep(0.25)
                continue
            if self.user or self.busy or not self.active:
                await asyncio.sleep(0.2)
                continue

            now = clock()
            # 1. Live physical trial-and-error on Arduino (when body is active).
            if (self.active and not self.mind.sleeping and not self.mind.muted
                    and now >= self.social.hold_until and not (self.social.allowed(self.mind) and self.social.changed(self.mind))
                    and self.memory.get("trials", True)
                    and now - self.learner.last_hw_at >= self.learner.hw_interval):
                self.learner.last_hw_at = now
                allow_sound = self.learner.allow_sound and not self.mind.muted and now >= self.sound_end + 10
                picked = self.learner.choose_hardware_trial(self.mind, allow_sound=allow_sound)
                if picked and not self.user and not self.busy and self.active:
                    arm, plan = picked
                    self.busy = True
                    version = self.generation
                    self.training_output = True
                    self.monitor.hardware = "виконую " + summary(plan)
                    self.learning.target = None
                    try:
                        silent = self.mind.muted or not allow_sound
                        ok = await self.channels.execute_parallel(plan, silent, version)
                        if ok and plan.rgb and version == self.generation:
                            observed = await self.wire.send({"device": "state"})
                            self.observe(observed)
                            ok = observed["active"] and observed["rgb"] == plan.rgb
                            self.memory.log("trial_rgb", dict(expected=plan.rgb, actual=observed["rgb"], matched=ok))
                        if version != self.generation or not self.learner.active:
                            continue
                        self.monitor.hardware = stamp() + (" OK " if ok else " збій ") + summary(plan)
                        self.learner.record_hardware_outcome(arm, ok=ok)
                        if ok:
                            self.last_hw_arm = arm
                            snap = dict(
                                event="trial", text="", body=self.body, mind=self.mind.context(),
                                hearing=self.hearing.snapshot(), last_sound=self.memory.get("last_sound"),
                            )
                            self.learning.complete(snap, plan, arm=arm)
                    except Exception as exc:
                        self.monitor.hardware = stamp() + " збій " + type(exc).__name__
                        self.learner.record_hardware_outcome(arm, ok=False)
                        self.offline(exc)
                    finally:
                        self.training_output = False
                        self.busy = False
                await asyncio.sleep(0.15)
                continue

            await asyncio.sleep(.1)

    async def practice_loop(self):
        """Keep inference independent of hardware practice, yielding to user input."""
        while True:
            if not self.learner.active or not self.active or self.user or (self.busy and not self.training_output):
                await asyncio.sleep(.1)
                continue
            gen_start = self.generation
            session = self.session
            try:
                def obsolete():
                    return (not self.learner.active or session != self.session or not self.active
                            or (self.busy and not self.training_output) or bool(self.user) or self.generation != gen_start)
                work = asyncio.create_task(self.learner.run_cognitive_trial(max_attempts=3, is_cancelled=obsolete))
                try:
                    while not work.done() and not obsolete():
                        await asyncio.wait([work], timeout=.05)
                    if work.done():
                        work.result()
                finally:
                    if not work.done():
                        work.cancel()
                    await asyncio.gather(work, return_exceptions=True)
                    self.monitor.current = ""
            except Exception as exc:
                error(f"Learn cycle error: {exc}")
            await asyncio.sleep(self.learner.cognitive_interval)

    def choose(self):
        if not self.active:
            return
        if self.user:
            job, self.user = self.user, None
            return job
        due = self.memory.due()
        if due and clock() >= self.retry:
            return "reminder", due[1], due[0]
        if clock() < self.social.hold_until:
            self.signal = None
            return
        if self.signal:
            signal, self.signal = self.signal, None
            if signal == "initiative" and not self.social.allowed(self.mind):
                return
            if not self.mind.muted and (signal == "button" or not self.mind.sleeping):
                return signal, "", None
        if self.social.allowed(self.mind) and self.social.changed(self.mind):
            self.social.remember(self.mind)
            return "initiative", "", None
        if not self.learner.active and clock() >= self.next_check:
            self.next_check = clock() + 60
            if not self.mind.muted:
                if self.memory.get("trials", True):
                    trial = self.learning.experiment(self.mind, time.time())
                    if trial:
                        return "trial", "", trial
                return ("wake" if self.mind.sleeping else "idle"), "", None

    async def run(self):
        while True:
            self.changed.clear()
            if self.training_output:
                await asyncio.sleep(.02)
                continue
            job = self.choose()
            if not job:
                await self.changed.wait()
                continue
            self.busy = True
            self.starting_chat = job[0] == "initiative"
            if job[0] == "reminder":
                self.retry = clock() + 30
            try:
                await self.act(*job)
            except Exception as exc:
                error(f"ValueError: {exc}" if type(exc) is ValueError else f"{type(exc).__name__} під час рішення або виконання")
            finally:
                self.busy = False
                self.starting_chat = False

    async def act(self, kind, text, task):
        version = self.generation
        last_sound = self.memory.get("last_sound")
        example = None
        if kind == "user":
            example = self.learning.retrieve(text, last_sound, self.body)
        elif kind == "noise":
            example = self.learning.retrieve_event_skill("noise")

        snapshot = dict(
            event=kind, text=text, body=self.body, mind=self.mind.context(),
            hearing=self.hearing.snapshot(),
            heard_event=vars(self.pending_hearing) if kind == "noise" and self.pending_hearing else None,
            now=time.strftime("%Y-%m-%d %H:%M:%S"), last_sound=last_sound,
            history=self.learning.history(), lessons=self.memory.get("lessons", {}),
            user_memory=self.memory.get("user_memory", [])[-8:],
            example=example,
            responding_to=self.social.context if kind == "user" else None,
            recent_openers=self.social.recent if kind == "initiative" else [],
            initiative_mode=self.social.mode,
        )
        if kind in ("user", "scheduled"):
            self.social.context = None
            self.memory.log("user", text)
        arm = None
        if kind == "trial":
            arm, plan = task
            task = None
        else:
            plan = await self.think(snapshot, version)
            if plan is None:
                return
            adjust(plan, snapshot)
        if version != self.generation or not self.active:
            return
        await self.execute(snapshot, plan, task, arm, version)

    async def think(self, snapshot, version):
        # Concurrently animate live thinking RGB/LCD while Ollama decides;
        # a newer message or power transition cancels inference immediately.
        if self.live_effects and self.active and not self.mind.muted and snapshot["event"] == "user":
            self.channels.start_thinking(
                self.mind.mood,
                version,
                show_lcd=(snapshot.get("event") == "user"),
            )
        thinking = asyncio.create_task(self.brain.decide(snapshot))
        try:
            while not thinking.done():
                await asyncio.wait([thinking], timeout=0.08)
                if version != self.generation:
                    return None
            return thinking.result()
        finally:
            await self.channels.stop_background()
            if not thinking.done():
                thinking.cancel()
            await asyncio.gather(thinking, return_exceptions=True)

    async def execute(self, snapshot, plan, task, arm, version):
        kind = snapshot["event"]
        last_sound = snapshot["last_sound"]
        spontaneous = kind in ("initiative", "noise", "button", "wake", "idle") and has_words(plan.reply)
        if spontaneous and (kind == "idle" or not self.social.allowed(self.mind) or plan.reply in self.social.recent):
            plan = plan.model_copy(update={"reply": ""})
            spontaneous = False
        if kind == "initiative" and not spontaneous:
            return
        if kind == "user" and plan.mode == "quiet":
            self.mind.muted = True
        self.mind.sleeping = plan.mode == "sleep"
        self.mind.mood = plan.mood
        self.mind.goal = plan.goal
        self.mind.save()
        self.next_check = clock() + plan.next_check_seconds
        autonomous = kind in ("idle", "noise", "button", "wake", "trial", "initiative")
        silent = (
            self.mind.muted or kind == "scheduled" or (self.learner.active and not self.learner.allow_sound) or
            (autonomous and last_sound and time.time() - last_sound["at"] < 65)
        )
        if silent:
            plan = plan.model_copy(update={"notes": []})
        steps = commands(plan, silent)
        if not steps:
            return
        if autonomous and not arm and self.memory.get("last_auto") == [cmd for cmd, _ in steps]:
            return
        if autonomous and steps:
            self.mind.change(boredom=-10, energy=-1)
        self.learning.target = None

        ok = await self.channels.execute_parallel(plan, silent, version, task_id=task)
        if not ok or version != self.generation or not self.active:
            return
        self.last_hw_arm = arm
        self.learning.complete(snapshot, plan, arm)
        if spontaneous:
            self.social.shown(plan.reply)
            self.mind.change(social_desire=-12)
            self.social.remember(self.mind)
        if autonomous and steps:
            self.memory.put("last_auto", [cmd for cmd, _ in steps])


async def main():
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(ROOT / "MCP.py")],
        env={k: os.environ[k] for k in ("ARDUINO_PORT", "SYSTEMROOT", "PATH", "TEMP", "TMP") if k in os.environ},
    )
    async with stdio_client(params) as streams:
        async with ClientSession(*streams) as session:
            await session.initialize()
            memory = Memory()
            bus = PriorityWire(SerialClient(session))
            bus.start()
            pet = Lumo(bus, memory, Brain(), live_effects=True)
            try:
                async with asyncio.TaskGroup() as group:
                    workers = [
                        group.create_task(fn())
                        for fn in (pet.poll, pet.tick, pet.run, pet.learn_loop, pet.practice_loop)
                    ]
                    await pet.input()
                    for worker in workers:
                        worker.cancel()
            finally:
                await pet.channels.stop_background()
                await bus.close()
                pet.mind.save()
                pet.learner.export_self_skills()
                try:
                    pet.learning.reflect()
                finally:
                    memory.db.close()


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
