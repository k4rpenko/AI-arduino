import asyncio
import unittest
from unittest.mock import AsyncMock
from AI import Lumo, Memory, PriorityWire
from test_lumo import state, plan


class LiveTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_queue(self):
        wire = AsyncMock()
        entered = asyncio.Event()
        release = asyncio.Event()

        async def send(cmd):
            entered.set()
            await release.wait()

        wire.send.side_effect = send
        bus = PriorityWire(wire)
        bus.start()
        self.addAsyncCleanup(bus.close)
        poll = asyncio.create_task(bus.send({"device": "state"}))
        await entered.wait()
        stale = asyncio.create_task(bus.send({"device": "buzzer"}))
        await asyncio.sleep(0)
        bus.epoch += 1
        release.set()
        await poll
        self.assertFalse(await stale)
        wire.send.assert_awaited_once()

    async def test_independent_practice_and_readback(self):
        mem = Memory(":memory:")
        self.addCleanup(mem.db.close)
        pet = Lumo(AsyncMock(), mem, AsyncMock())
        pet.observe(state())
        p = plan()
        p.notes = []
        p.rgb = [4, 5, 6]
        pet.learner.choose_hardware_trial = lambda *a, **k: ("test", p)
        started = asyncio.Event()
        wait = asyncio.Event()

        async def practice(**kwargs):
            started.set()
            await wait.wait()

        pet.learner.run_cognitive_trial = practice
        pet.wire.send.return_value = state()
        pet.handle_command("/learn full")
        async with asyncio.TaskGroup() as group:
            cog = group.create_task(pet.practice_loop())
            await asyncio.wait_for(started.wait(), 1)
            live = group.create_task(pet.learn_loop())
            await asyncio.sleep(.08)
            self.assertEqual(pet.wire.send.await_args.args[0]["device"], "state")
            self.assertFalse(pet.learning.history())
            self.assertFalse(mem.recent()[-1][-1]["matched"])
            pet.handle_command("/learn stop")
            live.cancel()
            cog.cancel()
