import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from AI import Lumo
from companion import Memory, Plan, commands, delay_for, explicit_color
from body import prepare, parse_state, screens


def state(active=True, uptime=100):
    return dict(active=active, uptime=uptime, lastInteraction=0, speaking=False,
                soundLevel=4, rgb=[0, 0, 0], top="", bottom="")


def plan():
    return Plan(mood="happy", intent="greeting", mode="awake", goal="", reply="",
                next_check_seconds=100, rgb=[], notes=[dict(hz=880, duration=20, gap_ms=0)])


class Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.memory = Memory(":memory:")
        self.addCleanup(self.memory.db.close)
        self.wire = AsyncMock()
        self.brain = AsyncMock()
        self.brain.decide.return_value = plan()
        self.pet = Lumo(self.wire, self.memory, self.brain)
        self.pet.observe(state())

    def test_wire(self):
        self.assertEqual(parse_state(json.dumps(state(False))), dict(state(False), feedback=0))
        for bad in ["OK", "ERR Disabled", '{"active":true}', '{"active":1}']:
            with self.assertRaises(ValueError):
                parse_state(bad)
        for cmd in [dict(device="power"), dict(device="rgb", red=True, green=0, blue=0),
                    dict(device="buzzer", hz=5001, duration=20)]:
            with self.assertRaises(ValueError):
                prepare(cmd)

    def test_pages(self):
        pages = screens("Привіт світе! " * 8)
        self.assertGreater(len(pages), 1)
        for page in pages:
            self.assertEqual(page, prepare(page))
            self.assertTrue(page["top"].isascii())

    def test_reminders(self):
        for text in ["Нагадай через 2 хвилини", "Remind me in 2 minutes",
                     "Напомни через 2 минуты", "Pripomeň o 2 minúty"]:
            self.assertEqual(delay_for(text), 120)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.db"
            m = Memory(path)
            m.schedule("tea", -1)
            m.log("user", "other message")
            m.db.close()
            m = Memory(path)
            self.assertEqual(m.due()[1], "tea")
            m.finish(m.due()[0])
            self.assertIsNone(m.due())
            m.db.close()

    async def test_muted(self):
        self.pet.mind.muted = True
        await self.pet.act("user", "play", None)
        self.wire.send.assert_not_awaited()

    async def test_off_during_thinking(self):
        async def disable(snapshot):
            self.pet.observe(state(False))
            return plan()
        self.brain.decide.side_effect = disable
        await self.pet.act("user", "play", None)
        self.wire.send.assert_not_awaited()
        self.assertIsNone(self.pet.choose())

    async def test_failure(self):
        self.wire.send.side_effect = ConnectionError("ERR No ACK")
        await self.pet.act("user", "play", None)
        self.assertIsNone(self.memory.get("last_sound"))
        self.assertFalse(self.pet.active)

    async def test_autonomy(self):
        self.pet.next_check = 0
        await self.pet.act(*self.pet.choose())
        self.assertEqual(self.memory.get("last_sound")["intent"], "greeting")
        self.assertEqual(self.wire.send.await_count, 1)

    def test_greetings(self):
        from companion import is_echo
        for greeting in ("привіт", "Привет", "Hello", "Ahoj"):
            self.assertFalse(is_echo(greeting, greeting + "!"))
        self.assertTrue(is_echo("Як справи?", "Як справи!"))

    def test_colors(self):
        self.assertEqual(explicit_color("Засвітися зеленим"), [0, 255, 0])
        self.assertIsNone(explicit_color("Не засвічуйся зеленим"))

    def test_limits(self):
        p = plan()
        p.notes[0].duration = 3000
        p.notes *= 3
        with self.assertRaises(ValueError):
            commands(p, False)


if __name__ == "__main__":
    unittest.main()

