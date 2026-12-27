import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Literal

from ollama import AsyncClient
from pydantic import BaseModel, ConfigDict, Field
from body import prepare, screens, line, lcd_text

ROOT = Path(__file__).resolve().parent
PROMPT = (ROOT / "prompt.md").read_text(encoding="utf-8-sig")
QUIET = re.compile(r"\b(тихо|тиша|мовчи|замовкни|молчи|тише|тишина|stop|mute|silence|quiet|ticho|mlč|stíchni|без звуку|без звука|не (?:пищ\w*|пік\w*|шум\w*)|no sound|don't beep|nepípaj)\b", re.I)
RESUME = re.compile(r"(можна звук|звук дозволено|увімкни звук|включи звук|можно звук|unmute|sound on|zapni zvuk|môžeš pípať)[.! ]*", re.I)
REMINDER = re.compile(r"нагадай|поклич|позви|напомни|позови|remind|call me|pripomeň|zavolaj", re.I)
DELAY = re.compile(r"\b(?:через|за|in|after|o)\s*(\d+)\s*(сек\w*|хв\w*|мин\w*|год\w*|час\w*|hod\w*|min\w*|sec\w*|hour\w*|[smh])\b", re.I)


def delay_for(text):
    match = DELAY.search(text)
    if not match or not REMINDER.search(text):
        return 0
    unit = match[2].lower()
    scale = 3600 if unit.startswith(("год", "час", "h")) else 60 if unit.startswith(("хв", "мин", "m")) else 1
    return int(match[1]) * scale


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Note(Strict):
    hz: int = Field(ge=100, le=5000)
    duration: int = Field(ge=10, le=3000)
    gap_ms: int = Field(ge=0, le=2000)


class Plan(Strict):
    mood: Literal["curious", "happy", "sleepy", "calm", "playful"]
    intent: str = Field(max_length=140)
    reply: str = Field(max_length=96)
    rgb: list[int] = Field(max_length=3)
    notes: list[Note] = Field(max_length=12)
    mode: Literal["awake", "sleep", "quiet"]
    goal: str = Field(max_length=100)
    next_check_seconds: int = Field(ge=30, le=1800)


def commands(plan, silent):
    result = []
    if plan.rgb:
        if len(plan.rgb) != 3:
            raise ValueError("RGB needs three values")
        r, g, b = plan.rgb
        result.append((prepare(dict(device="rgb", red=r, green=g, blue=b)), 0))
    if sum(n.duration for n in plan.notes) > 6000:
        raise ValueError("Sound budget exceeded")
    if any(x in plan.reply for x in ("{", "}", "<tool_call")):
        raise ValueError("Invalid LCD response")
    pages = screens(plan.reply)
    if pages:
        result.append((pages[0], 0))
    if not silent:
        for n in plan.notes:
            result.append((prepare(dict(device="buzzer", **n.model_dump())),
                           (n.duration + n.gap_ms) / 1000))
    for page in pages[1:]:
        result[-1] = (result[-1][0], result[-1][1] + 2.2)
        result.append((page, 0))
    return result


class Memory:
    def __init__(self, path=ROOT / "lumo.db"):
        self.db = sqlite3.connect(path, autocommit=True)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS events(at REAL, kind TEXT, data TEXT);
            CREATE TABLE IF NOT EXISTS tasks(due REAL, message TEXT);
        """)

    def put(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, json.dumps(value)))

    def get(self, key, default=None):
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def log(self, kind, data):
        self.db.execute("INSERT INTO events VALUES(?,?,?)",
                        (time.time(), kind, json.dumps(data, ensure_ascii=False)))

    def recent(self):
        rows = self.db.execute("SELECT at,kind,data FROM events ORDER BY rowid DESC LIMIT 12")
        return [[time.strftime("%m-%d %H:%M", time.localtime(t)), k, json.loads(d)]
                for t, k, d in rows][::-1]

    def schedule(self, text, delay):
        self.db.execute("INSERT INTO tasks VALUES(?,?)", (time.time() + delay, text))

    def due(self):
        return self.db.execute("SELECT rowid,message FROM tasks WHERE due<=? ORDER BY due LIMIT 1",
                               (time.time(),)).fetchone()

    def finish(self, task):
        self.db.execute("DELETE FROM tasks WHERE rowid=?", (task,))


class Mind:
    def __init__(self, memory):
        self.memory = memory
        self.values = memory.get("needs", dict(energy=80, curiosity=50, happiness=60,
                                              boredom=5, social_desire=30, attention=50))
        self.sleeping = memory.get("sleep", False)
        self.muted = memory.get("mute", False)
        self.mood = memory.get("mood", "curious")
        self.goal = memory.get("goal", "")
        self.last_user = memory.get("last_user", time.time())

    def change(self, **diff):
        for key, delta in diff.items():
            self.values[key] = max(0, min(100, self.values[key] + delta))

    def tick(self, dt):
        minutes = dt / 60
        self.change(energy=minutes * (2 if self.sleeping else -.25),
                    boredom=minutes * (-2 if self.sleeping else 1),
                    social_desire=minutes * .6, attention=-minutes,
                    curiosity=minutes * .25,
                    happiness=(55 - self.values["happiness"]) * min(1, minutes / 60))

    def save(self):
        for k, v in (("needs", self.values), ("sleep", self.sleeping), ("mute", self.muted),
                     ("mood", self.mood), ("goal", self.goal), ("last_user", self.last_user)):
            if self.memory.get(k) != v:
                self.memory.put(k, v)

    def context(self):
        return dict(**{k: round(v) for k, v in self.values.items()},
                    sleepiness=round(100 - self.values["energy"]), mood=self.mood,
                    sleeping=self.sleeping, muted=self.muted, goal=self.goal,
                    seconds_since_user=max(0, int(time.time() - self.last_user)))


def is_echo(text, reply):
    def normalize(value):
        return re.sub("[^a-z0-9]", "", line(value).lower())

    # Returning a greeting is a valid response even when punctuation differs.
    if re.fullmatch(r"(привіт|вітаю|добрий день|привет|здравствуй|здравствуйте|добрый день|hi|hello|hey|ahoj|čau|dobrý deň)[.!?, ]*",
                    text.strip(), re.I):
        return False
    answer = normalize(reply)
    return bool(answer and answer == normalize(text))


def has_words(text):
    # Reject faces such as :D, o_O, ^_^ and the thinking indicator.
    return bool(re.search(r"[^\W\d_]{2,}|\d+", text, re.UNICODE))


def response_schema():
    schema = Plan.model_json_schema()
    properties = schema["properties"]
    schema["properties"] = {
        "response_kind": {"type": "string", "enum": ["conversation", "gesture"]},
        "reply": properties.pop("reply"), **properties,
    }
    schema["required"].insert(0, "response_kind")
    return schema


SPEECH_PROMPT = PROMPT.split("## Spoken response")[-1].strip()
PROMPT, INITIATIVE_PROMPT = PROMPT.split("## Spoken response")[0].split("## Initiative")


class Opening(Strict):
    kind: Literal["question", "thought", "wait"]
    message: str
    mood: Literal["curious", "happy", "sleepy", "calm", "playful"]


class Brain:
    def __init__(self):
        self.client = AsyncClient(host="http://127.0.0.1:11434", timeout=45, trust_env=False)

    async def verbal_reply(self, current, history, draft=""):
        mood = current.get("mind", {}).get("mood", "calm")
        messages = [{"role": "system", "content": SPEECH_PROMPT + "\nCurrent mood: " + str(mood)}]
        for i, msg in enumerate(history[-6:]):
            if msg["role"] != "assistant" or not i:
                continue
            text = json.loads(msg["content"])["reply"]
            if has_words(text) and history[-6:][i-1]["role"] == "user":
                messages.extend([history[-6:][i-1], dict(role="assistant", content=text)])
        if current.get("responding_to"):
            messages[0]["content"] += "\nThe user is answering your last question. Continue that topic."
            messages.append(dict(role="assistant", content=current["responding_to"]))
        if has_words(draft):
            messages[0]["content"] += "\nOptional draft, correct it if irrelevant: " + draft
        messages.append(dict(role="user", content=current["text"]))
        result = await self.client.chat(model="qwen3:1.7b", messages=messages,
                                        think=True, keep_alive="10m",
                                        options=dict(num_predict=512, temperature=.55))
        reply = " ".join(result.message.content.split()).strip('"')
        if not has_words(reply) or len(reply) > 96 or is_echo(current["text"], reply):
            raise ValueError("Missing spoken LCD answer")
        return reply

    async def initiate(self, snapshot):
        recent = snapshot["recent_openers"]
        history = [m["content"] if m["role"] == "user" else json.loads(m["content"])["reply"]
                   for m in snapshot["history"][-6:]]
        context = dict(dialogue=history, preferences=snapshot["user_memory"][-3:],
                       sociability=snapshot["initiative_mode"],
                       mind=snapshot["mind"], previous_openers=recent, time=snapshot["now"])
        messages = [dict(role="system", content=INITIATIVE_PROMPT),
                    dict(role="user", content=json.dumps(context, ensure_ascii=False))]
        key = lambda t: re.sub("[^a-z0-9]", "", line(t).lower())
        blocked = {key(t) for t in recent + history}
        for attempt in range(2):
            result = await self.client.chat(model="qwen3:1.7b", messages=messages,
                format=Opening.model_json_schema(), think=False, keep_alive="10m",
                options=dict(num_predict=100, temperature=.8 + attempt * .1))
            opening = Opening.model_validate_json(result.message.content)
            reply = lcd_text(opening.message)
            if opening.kind == "wait":
                return None
            if len(screens(reply)) > 1:
                parts = re.split(r"(?<=[!?])\s+|\.\s+", opening.message.strip())
                reply = lcd_text(parts[-1])
            if opening.kind == "question":
                reply = reply.rstrip("!? ") + "?"
            if has_words(reply) and key(reply) not in blocked and len(screens(reply)) <= 2:
                return Plan(mood=opening.mood, intent=opening.kind, reply=reply,
                            rgb=[], notes=[], mode="awake", goal=snapshot["mind"]["goal"],
                            next_check_seconds=90)
            messages[0]["content"] += "\nTry a different idea in just 2-3 short words."
        return None

    async def decide(self, snapshot, retry_hints=None, temperature=None):
        if snapshot["event"] == "initiative":
            return await self.initiate(snapshot)
        current = snapshot.copy()
        history = current.pop("history", [])
        def key(value):
            return re.sub(r"[^a-z0-9]", "", line(value).lower())
        answers = [key(json.loads(m["content"])["reply"]) for m in history if m["role"] == "assistant"]
        repeated = {a for a in answers if a and answers.count(a) > 1}
        if repeated:
            history = history.copy()
            for i in range(len(history)-1, -1, -1):
                if i >= len(history) or history[i]["role"] != "assistant":
                    continue
                if key(json.loads(history[i]["content"])["reply"]) in repeated:
                    del history[i-1 if i and history[i-1]["role"] == "user" else i:i+1]
        example = current.pop("example", None)
        sys_prompt = PROMPT
        if retry_hints:
            sys_prompt += "\nFix these issues from previous try:\n- " + "\n- ".join(retry_hints)
        messages = [{"role": "system", "content": sys_prompt}]
        user_turn = current["event"] == "user"
        if example:
            messages.extend(example)
        for msg in history:
            if msg["role"] == "user":
                messages.append(msg)
            else:
                past = json.loads(msg["content"])
                if has_words(past["reply"]):
                    messages.append(dict(role="assistant", content=past["reply"]))
                else:
                    past.pop("reply")
                    messages.append(dict(role="assistant", content=json.dumps(past)))
        if user_turn:
            if current.get("responding_to"):
                messages.append(dict(role="assistant", content=current["responding_to"]))
            text = current.pop("text")
            messages.append({"role": "user", "content": "Background data only: " + json.dumps(current, ensure_ascii=False)})
            messages.append({"role": "user", "content": text})
        else:
            messages.append({"role": "user", "content": json.dumps(current, ensure_ascii=False)})
        base_temp = (0.35 if user_turn else 0.55) if temperature is None else temperature
        for attempt in range(2):
            try:
                result = await self.client.chat(
                    model="qwen3:1.7b", messages=messages, think=False,
                    format=response_schema() if user_turn else Plan.model_json_schema(), keep_alive="10m",
                    options=dict(num_ctx=4096, num_predict=420, temperature=min(0.95, base_temp + .15 * attempt)))
                data = json.loads(result.message.content)
                if not isinstance(data, dict):
                    raise ValueError("Invalid response")
                verbal = user_turn and data.pop("response_kind", "conversation") == "conversation"
                plan = Plan.model_validate(data)
                if snapshot["event"] == "user":
                    rgb = explicit_color(snapshot["text"])
                    if rgb:
                        plan.rgb = rgb
                if verbal or (user_turn and (current.get("responding_to") or key(plan.reply) in repeated)):
                    plan.reply = await self.verbal_reply(dict(current, text=text), history, plan.reply if not attempt and key(plan.reply) not in answers else "")
                plan.reply = lcd_text(plan.reply)
                if user_turn and key(plan.reply) and key(plan.reply) in answers[-3:]:
                    if not attempt:
                        history = []
                        messages = messages[:1] + messages[-2:]
                        continue
                    if key(plan.reply) in repeated:
                        raise ValueError("Repeated LCD answer")
                commands(plan, False)
                if snapshot["event"] == "user" and is_echo(snapshot["text"], plan.reply):
                    raise ValueError("Модель двічі повторила повідомлення")
                if snapshot["event"] == "reminder" and not plan.reply.strip():
                    raise ValueError("Missing reminder")
                return plan
            except ValueError:
                if attempt:
                    raise
                messages[0]["content"] += "\nRetry. Valid short plan, no echo. RGB is [] or three bytes."


def explicit_color(text):
    text = text.lower()
    if not re.search(r"світ|свет|ламп|rgb|колір|кольор|цвет|light|colour|color|sviet|farb", text):
        return None
    if re.search(r"\b(не|not|no|don't|ніколи|никогда|never|why|чому|як|how|вимк\w*|выкл\w*|off)\b|\?", text):
        return None
    colors = {
        r"зелен|зелён|green|zelen": [0, 255, 0],
        r"червон|красн|red\b|červen": [255, 0, 0],
        r"син|blue|modr": [0, 0, 255],
        r"жовт|жёлт|желт|yellow|žlt": [255, 255, 0],
    }
    found = [rgb for pattern, rgb in colors.items() if re.search(r"\b(?:" + pattern + ")", text)]
    return found[0] if len(found) == 1 else None

