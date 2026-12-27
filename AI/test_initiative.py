import asyncio
import unittest
from unittest.mock import AsyncMock
from AI import Lumo, Memory
from test_lumo import state, plan


class SocialTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        mem = Memory(":memory:")
        self.addCleanup(mem.db.close)
        self.pet = Lumo(AsyncMock(), mem, AsyncMock())
        self.pet.observe(state())
        p = plan()
        p.reply = "Do you like jazz?"
        p.notes = []
        self.pet.brain.decide.return_value = p

    async def test_reply_context(self):
        pet = self.pet
        pet.mind.change(curiosity=20)
        job = pet.choose()
        self.assertEqual(job[0], "initiative")
        await pet.act(*job)
        self.assertEqual(pet.social.awaiting, "Do you like jazz?")
        pet.next_check = 0
        self.assertIsNone(pet.choose())
        pet.social.reply()
        await pet.act("user", "так", None)
        self.assertEqual(pet.brain.decide.await_args.args[0]["responding_to"], "Do you like jazz?")
        self.assertIn("jazz",pet.learning.history()[0]["content"])

    async def test_silence(self):
        pet = self.pet
        pet.mind.muted = True
        pet.mind.change(curiosity=22)
        self.assertIsNone(pet.choose())
        pet.mind.muted = False
        pet.brain.decide.return_value = None
        await pet.act(*pet.choose())
        self.assertIsNone(pet.choose())
        pet.wire.send.assert_not_awaited()

    async def test_no_timer_question(self):
        await self.pet.act("idle", "", None)
        self.pet.wire.send.assert_not_awaited()

    async def test_social_off(self):
        self.pet.handle_command("/social off")
        await self.pet.act("initiative", "", None)
        self.pet.wire.send.assert_not_awaited()
