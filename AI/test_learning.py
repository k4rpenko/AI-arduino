import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from AI import Lumo
from body import parse_state
from companion import Memory, Plan, commands
from learning import DATA, Learning, rating
from test_lumo import state, plan


class LearningTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.mem = Memory(self.root / "test.db")
        self.addCleanup(self.mem.db.close)
        self.wire = AsyncMock()
        self.pet = Lumo(self.wire, self.mem, AsyncMock())
        self.pet.brain.decide.return_value = plan()
        self.pet.observe(state())
        self.learn = self.pet.learning

    async def test_export(self):
        await self.pet.act("user", "дай звук", None)
        self.assertTrue(self.pet.feedback(1, "explicit"))
        self.assertFalse(self.pet.feedback(1, "explicit"))
        self.learn.reflect()
        self.learn.reflect()
        rows = (self.root / "data/verified.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(rows), 1)
        self.assertEqual(Plan.model_validate_json(json.loads(rows[0])["messages"][1]["content"]), plan())
        self.assertTrue(self.mem.get("lessons"))
        self.assertEqual([m["role"] for m in self.learn.history()], ["user", "assistant"])

    async def test_negative_trial(self):
        self.pet.mind.last_user = 0
        self.pet.next_check = 0
        job = self.pet.choose()
        self.assertEqual(job[0], "trial")
        await self.pet.act(*job)
        self.assertEqual(self.wire.send.await_args.args[0]["device"], "rgb")
        s = dict(state(), lastInteraction=42, feedback=-1)
        self.pet.observe(parse_state(json.dumps(s)))
        self.learn.reflect()
        self.assertEqual(self.mem.get("arms")[job[2][0]], -1)
        self.assertIsNone(self.learn.experiment(self.pet.mind, time.time()))
        for i in range(1, 10):
            arm, p = self.learn.experiment(self.pet.mind, time.time()+i*400)
            self.assertNotEqual(arm, job[2][0])
            self.assertFalse(p.notes)
            self.assertLessEqual(max(p.rgb), 48)

    async def test_no_false_success(self):
        self.wire.send.side_effect = ConnectionError("test")
        await self.pet.act("user", "play", None)
        self.assertFalse(self.pet.feedback(1, "explicit"))
        self.assertFalse(self.learn.history())

    async def test_natural_feedback(self):
        await self.pet.act("user", "play", None)
        self.assertTrue(self.pet.feedback(rating("Молодець!"), "text"))
        self.learn.reflect()
        self.assertEqual((self.root / "data/verified.jsonl").stat().st_size, 0)
        self.assertEqual(rating("Можливо"), 0)

    async def test_context(self):
        self.mem.put("last_sound", dict(at=time.time(), command=dict(hz=500,duration=1000)))
        await self.pet.act("user", "ого а більш помякше і коротко", None)
        cmd = self.wire.send.await_args.args[0]
        self.assertEqual((cmd["duration"], cmd["hz"]), (500,400))

    async def test_color_does_not_repeat_sound(self):
        self.pet.body["rgb"] = [255, 0, 0]
        self.pet.brain.decide.return_value.rgb = [255, 0, 0]
        await self.pet.act("user", "зміни колір", None)
        self.wire.send.assert_awaited_once()
        cmd = self.wire.send.await_args.args[0]
        self.assertEqual(cmd["device"], "rgb")
        self.assertNotEqual(cmd["red"], 255)

    def test_trial_guards(self):
        self.pet.mind.last_user = 0
        for key in ("muted", "sleeping"):
            setattr(self.pet.mind,key,True)
            self.assertIsNone(self.learn.experiment(self.pet.mind,time.time()))
            setattr(self.pet.mind,key,False)
        self.mem.put("trials",False)
        self.assertIsNone(self.learn.experiment(self.pet.mind,time.time()))

    def test_fact_restart(self):
        self.learn.learn_fact("Мені подобається зелений")
        self.learn.learn_fact("Мені подобається синій?")
        other = Memory(self.root / "test.db")
        self.assertEqual(other.get("user_memory"), ["Мені подобається зелений"])
        other.db.close()

    def test_dataset(self):
        seen = set()
        for file in ("synthetic.jsonl", "evaluation.jsonl"):
            with (DATA / file).open(encoding="utf-8") as rows:
                for row in rows:
                    req, ans = json.loads(row)["messages"]
                    self.assertNotIn(req["content"], seen)
                    seen.add(req["content"])
                    self.assertTrue(commands(Plan.model_validate_json(ans["content"]),False))
        self.assertGreater(len(seen), 10000)
        pair = self.learn.retrieve("Beep at 250 Hz for 60 ms",None,state())
        self.assertEqual(Plan.model_validate_json(pair[1]["content"]).notes[0].hz,250)

