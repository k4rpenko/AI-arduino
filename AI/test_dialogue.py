import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from companion import Brain, Memory, has_words
from learning import Learning
from test_lumo import plan, state
import json


class Dialogue(unittest.IsolatedAsyncioTestCase):
    async def test_face_replaced_by_model_text(self):
        brain = Brain()
        brain.client = AsyncMock()
        p = plan().model_dump()
        p.update(response_kind="conversation", reply="^_^")
        def result(s):
            return SimpleNamespace(message=SimpleNamespace(content=s))
        brain.client.chat.side_effect = [result(json.dumps(p)), result("Feeling good")]
        reply = await brain.decide(dict(event="user", text="How are you?"))
        self.assertEqual(reply.reply, "Feeling good")
        self.assertFalse(has_words(":D"))

    def test_trials_are_not_dialogue(self):
        mem = Memory(":memory:")
        self.addCleanup(mem.db.close)
        learning = Learning(mem)
        for i in range(12):
            learning.complete(dict(event="trial" if i else "user", text="hi",
                                   body=state(), mind={}, last_sound=None), plan())
        self.assertEqual(len(learning.history()), 2)

class LCDTests(unittest.TestCase):
    def test_punctuation(self):
        from body import lcd_text
        self.assertEqual(lcd_text("Hi. Test..."), "Hi Test")
        self.assertEqual(lcd_text("3.14! o_O ._."), "3.14! o_O ._.")
