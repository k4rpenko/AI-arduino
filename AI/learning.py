"""Local episodic memory, feedback and bounded exploration."""
import json
from functools import lru_cache
import random
import re
import time
from collections import Counter
from pathlib import Path

from companion import Note, Plan

DATA = Path(__file__).resolve().parent / "data"
POS = {"молодець", "класно", "сподобалось", "ого прикольно", "good job", "nice", "молодец", "výborne"}
NEG = {"ні не так", "не сподобалось", "занадто голосно", "нет не так", "too loud", "wrong", "zle"}
FACT = re.compile(r"^(мені (не )?подоба\w*|я (не )?люблю|мене звати|мене драту\w*|мне (не )?нрав\w*|меня зовут|i (like|love|prefer|hate|dislike|don't like)|my name is|mám rád\w*|nemám rád\w*|volám sa)\b", re.I)


def rating(text):
    if text in ("+", "-"):
        return 1 if text == "+" else -1
    key = re.sub(r"[!.,]+", "", text.casefold()).strip()
    return int(key in POS) - int(key in NEG)


def encode(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def category(text):
    t = text.casefold()
    if re.search(r"коротш|коротко|короче|shorter|kratš", t):
        return "shorter"
    if re.search(r"(?:змін|поміня|інш)\w* колір|(?:смени|поменяй|другой) цвет|change (the )?colou?r|zmeň farbu", t):
        return "change"
    if re.search(r"пікн|звук|писк|beep|pípni|пищ", t):
        return "beep"
    return ""


def adjust(plan, snapshot):
    if snapshot["event"] != "user":
        return
    text = snapshot["text"].lower()
    if re.search(r"\?|^(не |don't |do not |why |чому |почему |як |ні |no )", text):
        return
    kind = category(text)
    last = snapshot.get("last_sound") or {}
    previous = last.get("command", {})
    if (kind == "shorter" and previous and time.time() - last["at"] < 120
            and not re.search(r"текст|відповід|reply|text|ответ|слово", text)
            and not re.search(r"\d", text)):
        hz = previous["hz"]
        if re.search(r"м[’']?як|soft|мяг", text):
            hz = max(100, round(hz * .8))
        plan.notes = [Note(hz=hz, duration=max(10, previous["duration"] // 2), gap_ms=0)]
        plan.rgb = []
        plan.intent = "Shorten the previous tone"
    color_only = kind == "change" and not re.search(r"звук|мелод|пікн|пищ|beep|sound|píp|tone", text)
    sound_only = kind == "beep" and not re.search(r"колір|кольор|цвет|світ|rgb|color|colour|farb", text)
    if color_only:
        plan.notes = []
        plan.intent = "Change the current color"
        if not plan.rgb or plan.rgb == snapshot["body"]["rgb"]:
            plan.rgb = random.choice([c for c in ([0, 60, 90], [70, 0, 80], [25, 90, 0])
                                      if c != snapshot["body"]["rgb"]])
        if re.search(r"звук|sound|beep|zvuk", plan.reply, re.I):
            plan.reply = ""
    if sound_only and plan.notes:
        plan.rgb = []
    if (color_only or sound_only or kind == "shorter") and (plan.notes or plan.rgb):
        for item in reversed(snapshot.get("history", [])):
            if item["role"] == "assistant":
                if json.loads(item["content"])["reply"] == plan.reply:
                    plan.reply = ""
                break


class Learning:
    def __init__(self, memory, folder=None):
        self.mem = memory
        self.db = memory.db
        self.folder = folder
        if folder is None:
            filename = self.db.execute("PRAGMA database_list").fetchone()[2]
            if filename:
                self.folder = Path(filename).parent / "data"
        self.db.execute("""CREATE TABLE IF NOT EXISTS episodes(
            id INTEGER PRIMARY KEY, at REAL, kind TEXT, request TEXT, plan TEXT,
            score INTEGER, source TEXT, arm TEXT)""")
        self.target = None
        self.dirty = True
        self.examples = self.index(DATA / "synthetic.jsonl")

    @classmethod
    @lru_cache(maxsize=1)
    def index(cls, dataset):
        examples = {}
        if dataset.exists():
            with dataset.open(encoding="utf-8") as f:
                while True:
                    pos = f.tell()
                    row = f.readline()
                    if not row:
                        break
                    req = json.loads(json.loads(row)["messages"][0]["content"])
                    text = req["text"]
                    kind = "rgb" if "RGB" in text else category(text)
                    params = cls.parameters(kind, text, req.get("last_sound"), req.get("body"))
                    examples.setdefault(kind, []).append((params, pos))
        return examples

    @staticmethod
    def parameters(kind, text, sound, body):
        if kind == "shorter" and sound:
            cmd = sound["command"]
            return [cmd["hz"], cmd["duration"]]
        if kind == "change" and body:
            return body["rgb"]
        return [int(x) for x in re.findall(r"\d+", text)]

    def retrieve_self_skill(self, text, sound, body):
        """Recall a verified high-scoring skill learned during /learn full."""
        exists = self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='self_skills'"
        ).fetchone()
        if not exists:
            return None
        kind = "rgb" if "rgb" in text.lower() else category(text)
        cat_map = {
            "rgb": "explicit_rgb",
            "change": "change_color",
            "beep": "beep_exact",
            "shorter": "shorter_sound",
        }
        target_cat = cat_map.get(kind)
        if not target_cat:
            # Also support melody, quiet, and memory-recall self-skills!
            t = text.casefold()
            if re.search(r"мелод|tune|melód|пісн|song", t):
                target_cat = "melody_creativity"
            elif re.search(r"чому|нащо|why.*beep|пищав|пікнув", t):
                target_cat = "memory_recall"
            elif re.search(r"тихо|quiet|без звуку|ticho", t):
                target_cat = "quiet_obedience"
        if not target_cat:
            return None
        row = self.db.execute(
            """SELECT request, plan FROM self_skills
               WHERE category=? AND quality>=0.85
               ORDER BY quality DESC, at DESC LIMIT 1""",
            (target_cat,),
        ).fetchone()
        if not row:
            return None
        return [dict(role="user", content=row[0]), dict(role="assistant", content=row[1])]

    def retrieve_event_skill(self, event):
        """Recall a verified self-learned skill for a non-user event (e.g. noise)."""
        if event != "noise":
            return None
        exists = self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='self_skills'"
        ).fetchone()
        if not exists:
            return None
        row = self.db.execute(
            """SELECT request, plan FROM self_skills
               WHERE category='hearing_reaction' AND quality>=0.85
               ORDER BY quality DESC, at DESC LIMIT 1"""
        ).fetchone()
        if not row:
            return None
        return [dict(role="user", content=row[0]), dict(role="assistant", content=row[1])]

    def retrieve(self, text, sound, body):
        kind = "rgb" if "rgb" in text.lower() else category(text)
        if kind and self.examples.get(kind) and "?" not in text and not re.search(r"\b(не|not|no|never)\b", text, re.I):
            target = self.parameters(kind, text, sound, body)
            if len(target) == (3 if kind in ("rgb", "change") else 2):
                _, pos = min(self.examples[kind], key=lambda item:
                             sum(abs(a-b) for a,b in zip(target, item[0])))
                with (DATA / "synthetic.jsonl").open(encoding="utf-8") as f:
                    f.seek(pos)
                    return json.loads(f.readline())["messages"]
        return self.retrieve_self_skill(text, sound, body)

    def learn_fact(self, text):
        if "?" in text:
            return
        if FACT.match(text) or re.match(r"^(запам[’'ʼ]?ятай|запомни|remember|zapamätaj)\b", text, re.I):
            facts = self.mem.get("user_memory", [])
            fact = text[:160]
            self.mem.put("user_memory", ([f for f in facts if f != fact] + [fact])[-32:])

    def history(self):
        rows = self.db.execute("SELECT kind,request,plan,score FROM episodes WHERE kind='user' ORDER BY id DESC LIMIT 8")
        messages = []
        for kind, raw, plan, score in reversed(rows.fetchall()):
            req, p = json.loads(raw), json.loads(plan)
            if req.get("responding_to"):
                messages.append(dict(role="assistant", content=encode(dict(reply=req["responding_to"]))))
            if kind == "user":
                messages.append(dict(role="user", content=req["text"][:150]))
            action = dict(reply=p["reply"], rgb=p["rgb"], notes=p["notes"][:2])
            if score:
                action["rating"] = score
            messages.append(dict(role="assistant", content=encode(action)))
        return messages

    def complete(self, snapshot, plan, arm=None):
        # Called only after all commands were acknowledged without interruption.
        req = {k: snapshot[k] for k in ("event", "text", "body", "mind", "last_sound")}
        if snapshot.get("responding_to"):
            req["responding_to"] = snapshot["responding_to"]
        self.target = self.db.execute(
            "INSERT INTO episodes(at,kind,request,plan,arm) VALUES(?,?,?,?,?)",
            (time.time(), req["event"], encode(req), plan.model_dump_json(), arm)).lastrowid

    def vote(self, score, source):
        if not self.target or score not in (-1, 1):
            return False
        changed = self.db.execute("""UPDATE episodes SET score=?, source=?
            WHERE id=? AND at>=? AND score IS NULL""",
            (score, source, self.target, time.time() - 90)).rowcount
        if changed:
            self.dirty = True
            self.mem.put("latest_feedback", {"score": score, "episode": self.target})
        return bool(changed)

    def reflect(self):
        if not self.dirty:
            return
        votes = Counter()
        patterns = Counter()
        for raw, score, arm in self.db.execute(
                "SELECT plan,score,arm FROM episodes WHERE score IS NOT NULL ORDER BY id DESC LIMIT 300"):
            p = json.loads(raw)
            if arm:
                votes[arm] += score
            if p["rgb"]:
                patterns["RGB " + str(p["rgb"])] += score
            if p["notes"]:
                n = p["notes"][0]
                patterns[f"tone {n['hz']}Hz {n['duration']}ms"] += score
        self.mem.put("lessons", dict(sorted(((k, v) for k, v in patterns.items() if v),
                                             key=lambda pair: -abs(pair[1]))[:8]))
        self.mem.put("arms", dict(votes))
        if self.folder:
            self.folder.mkdir(exist_ok=True, parents=True)
            out = self.folder / "verified.jsonl"
            tmp = out.with_suffix(".tmp")
            with tmp.open("w", encoding="utf-8") as f:
                for req, plan in self.db.execute("""SELECT request,plan FROM episodes
                        WHERE score=1 AND source IN ('explicit','button') AND kind='user'"""):
                    f.write(encode(dict(messages=[dict(role="user", content=req),
                                                  dict(role="assistant", content=plan)])) + "\n")
            tmp.replace(out)
        self.dirty = False

    def experiment(self, mind, now):
        if not self.mem.get("trials", True):
            return None
        if (mind.muted or mind.sleeping or now - mind.last_user < 120
                or now - self.mem.get("trial_at", 0) < 300):
            return None
        arms = {"aqua": [0, 32, 48], "violet": [36, 0, 42], "leaf": [8, 40, 4],
                "amber": [45, 18, 0]}
        if self.mem.get("trial_sound", False) and now - self.mem.get("last_sound", {}).get("at", 0) >= 65:
            arms.update({"low": 330, "mid": 440})
        scores = self.mem.get("arms", {})
        allowed = [a for a in arms if scores.get(a, 0) >= 0]
        last = self.mem.get("previous_trial")
        if len(allowed) > 1 and last in allowed:
            allowed.remove(last)
        if not allowed:
            return None
        best = max(scores.get(a, 0) for a in allowed)
        pool = allowed if random.random() < .25 else [a for a in allowed if scores.get(a, 0) == best]
        arm = random.choice(pool)
        value = arms[arm]
        tone = isinstance(value, int)
        self.mem.put("trial_at", now)
        self.mem.put("previous_trial", arm)
        return arm, Plan(mood=mind.mood, intent="Try a brief tone" if tone else "Try a soft color",
                         reply="", rgb=[] if tone else value,
                         notes=[Note(hz=value, duration=75, gap_ms=0)] if tone else [],
                         goal=mind.goal, mode="awake", next_check_seconds=90)

