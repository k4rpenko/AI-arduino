import asyncio
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from pathlib import Path
from prompt_toolkit import PromptSession
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from AI import Lumo, Memory
from test_lumo import state, plan


class MonitorTests(unittest.IsolatedAsyncioTestCase):
    async def test_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.db"
            mem = Memory(path)
            pet = Lumo(AsyncMock(), mem, AsyncMock())
            pet.observe(state())
            pet.handle_command("/learn quiet")
            pet.learner.pick_category = lambda: "change_color"
            p = plan()
            p.notes = []
            p.rgb = [255, 255, 255]
            pet.brain.decide.side_effect = [plan(), p]
            await pet.learner.run_cognitive_trial()
            printout = pet.handle_command("/stats")
            self.assertIn("виправлено 1", printout)
            self.assertIn("1/1", printout)
            mem.db.close()
            reopened = Memory(path)
            try:
                pet = Lumo(AsyncMock(), reopened, AsyncMock())
                log = pet.handle_command("/history")
                self.assertIn("Зміна кольору", log)
                self.assertIn("2. RGB", log)
            finally:
                reopened.db.close()

    async def test_refresh(self):
        mem = Memory(":memory:")
        self.addCleanup(mem.db.close)
        pet = Lumo(AsyncMock(), mem, AsyncMock())
        pet.handle_command("/live")
        with create_pipe_input() as inp, create_app_session(input=inp, output=DummyOutput()):
            pet.monitor.terminal = PromptSession(input=inp, output=DummyOutput())
            with patch("sys.stdin.isatty",return_value=True), patch("sys.stdout.isatty",return_value=True):
                task = asyncio.create_task(pet.monitor.read(pet))
                inp.send_text("при")
                await asyncio.sleep(.2)
                pet.observe(state())
                await asyncio.sleep(.5)
                inp.send_text("віт\r")
                self.assertEqual(await asyncio.wait_for(task, 3), "привіт")
