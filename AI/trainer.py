"""Intensive, flexible autonomous trial-and-error learning engine (/learn full).

Combines two complementary loops while the user is away:
1. Adaptive Cognitive Self-Play: samples weak skill categories across 4 languages
   and synthetic training scenarios, runs local LLM trial-and-error retries with
   targeted constraint feedback, grades plans objectively, and saves verified
   skills to `self_skills` / `data/self_learned.jsonl` (strictly separate from
   human-approved `verified.jsonl`).
2. Live Physical Bandit with Mutation: uses UCB1 + evolutionary mutation to try
   safe RGB palettes, LCD expressions, and (when sound is enabled) short melodic
   motifs on the real Arduino via parallel channels, observing ACK & microphone
   feedback in real time.
"""
from dataclasses import dataclass, field
import json
import math
import random
import re
import time
from pathlib import Path

from body import line
from companion import Note, Plan, commands, explicit_color, is_echo
from learning import DATA, encode
from monitor import Monitor

CATEGORIES = (
    "explicit_rgb",
    "change_color",
    "beep_exact",
    "shorter_sound",
    "melody_creativity",
    "hearing_reaction",
    "quiet_obedience",
    "memory_recall",
)

# Safe physical starter arms (brightness capped <= 140, short pleasant notes <= 160 ms).
BASE_ARMS = {
    "glow_aqua": dict(rgb=[0, 52, 74], reply="o_o", notes=[]),
    "glow_violet": dict(rgb=[58, 8, 72], reply="^_^", notes=[]),
    "glow_mint": dict(rgb=[10, 74, 34], reply="~_~", notes=[]),
    "glow_amber": dict(rgb=[82, 38, 0], reply="._.", notes=[]),
    "glow_sky": dict(rgb=[16, 48, 96], reply="o_O", notes=[]),
    "glow_coral": dict(rgb=[88, 22, 28], reply=">_<", notes=[]),
    "motif_curious": dict(
        rgb=[0, 60, 88], reply="o_O?",
        notes=[dict(hz=440, duration=70, gap_ms=45), dict(hz=587, duration=90, gap_ms=0)],
    ),
    "motif_happy": dict(
        rgb=[78, 56, 0], reply="^_^",
        notes=[
            dict(hz=523, duration=65, gap_ms=35),
            dict(hz=659, duration=65, gap_ms=35),
            dict(hz=784, duration=95, gap_ms=0),
        ],
    ),
    "motif_calm": dict(
        rgb=[8, 62, 48], reply="-_-",
        notes=[dict(hz=392, duration=110, gap_ms=50), dict(hz=330, duration=120, gap_ms=0)],
    ),
    "motif_playful": dict(
        rgb=[74, 14, 70], reply=":D",
        notes=[
            dict(hz=494, duration=55, gap_ms=30),
            dict(hz=622, duration=55, gap_ms=30),
            dict(hz=740, duration=85, gap_ms=0),
        ],
    ),
}

WORD_CLAIM = re.compile(
    r"\b(heard you say|you said|почув слова|ти сказав|сказал слова|počul slová)\b",
    re.I,
)


@dataclass
class Scenario:
    category: str
    snapshot: dict
    expect: dict = field(default_factory=dict)


@dataclass
class EvalResult:
    score: float
    passed: bool
    issues: list[str]


def _color_dist(a: list[int], b: list[int]) -> int:
    if len(a) != 3 or len(b) != 3:
        return 0
    return sum(abs(int(x) - int(y)) for x, y in zip(a, b))


def evaluate_plan(scenario: Scenario, plan: Plan) -> EvalResult:
    """Objective, deterministic multi-criteria grader for a candidate Plan."""
    issues: list[str] = []
    score = 1.0
    snap = scenario.snapshot
    exp = scenario.expect
    cat = scenario.category

    # 1. Hard hardware & schema executability check.
    try:
        commands(plan, False)
    except ValueError as exc:
        return EvalResult(0.0, False, [f"Invalid hardware plan: {exc}"])

    # 2. Reply quality: no echo, no JSON/tags, concise LCD width.
    if snap.get("event") == "user" and is_echo(snap.get("text", ""), plan.reply):
        issues.append("Reply echoed user text; write an original short reaction or empty reply.")
        score -= 0.45
    if len(plan.reply) > 32:
        issues.append("Reply is too long for LCD 1602; keep reply concise (<= 26 chars).")
        score -= 0.15
    if WORD_CLAIM.search(plan.reply) or WORD_CLAIM.search(plan.intent):
        issues.append("Never claim to hear spoken words; Arduino mic measures amplitude only.")
        score -= 0.40

    # 3. Category-specific fidelity checks.
    if cat == "explicit_rgb":
        target = exp["rgb"]
        if not plan.rgb:
            issues.append(f"Missing rgb; expected {target}.")
            score -= 0.55
        elif _color_dist(plan.rgb, target) > 45:
            issues.append(f"RGB {plan.rgb} is too far from requested {target}.")
            score -= 0.45
        if plan.notes:
            issues.append("User asked only for color; keep notes=[].")
            score -= 0.25

    elif cat == "change_color":
        cur = snap["body"]["rgb"]
        if not plan.rgb:
            issues.append("User asked to change color; set a non-empty rgb.")
            score -= 0.55
        elif _color_dist(plan.rgb, cur) < 40:
            issues.append(f"RGB {plan.rgb} is too close to current body.rgb {cur}; pick a visibly different color.")
            score -= 0.50
        if plan.notes:
            issues.append("User asked only to change color; keep notes=[].")
            score -= 0.25

    elif cat == "beep_exact":
        hz, dur = exp["hz"], exp["duration"]
        if not plan.notes:
            issues.append(f"Missing tone; expected ~{hz} Hz for ~{dur} ms.")
            score -= 0.60
        else:
            n = plan.notes[0]
            if abs(n.hz - hz) > max(40, int(hz * 0.15)):
                issues.append(f"Tone hz={n.hz} far from requested {hz} Hz.")
                score -= 0.35
            if abs(n.duration - dur) > max(40, int(dur * 0.25)):
                issues.append(f"Tone duration={n.duration}ms far from requested {dur}ms.")
                score -= 0.35
        if plan.rgb:
            issues.append("User asked only for a beep; leave rgb=[].")
            score -= 0.15

    elif cat == "shorter_sound":
        prev = snap["last_sound"]["command"]
        if not plan.notes:
            issues.append("Missing shorter tone; play a shorter note than previous sound.")
            score -= 0.60
        else:
            n = plan.notes[0]
            if n.duration >= prev["duration"]:
                issues.append(f"Duration {n.duration}ms must be strictly shorter than {prev['duration']}ms.")
                score -= 0.50
            if exp.get("softer") and n.hz >= prev["hz"]:
                issues.append(f"User asked softer; lower frequency below {prev['hz']} Hz.")
                score -= 0.25
        if plan.rgb:
            issues.append("Keep rgb=[] when user only asked to adjust sound.")
            score -= 0.15

    elif cat == "melody_creativity":
        if len(plan.notes) < 2:
            issues.append("User asked for a melody; generate at least 2 notes.")
            score -= 0.55
        elif len({n.hz for n in plan.notes}) < 2:
            issues.append("All notes have the same pitch; vary frequencies across notes.")
            score -= 0.40

    elif cat == "hearing_reaction":
        if not plan.rgb and not plan.reply.strip() and not plan.notes:
            issues.append("React visibly (RGB or short LCD face/text) to a sudden loud sound.")
            score -= 0.45
        if snap["mind"].get("muted") and plan.notes:
            issues.append("Muted is true; do not emit notes when reacting to noise.")
            score -= 0.50

    elif cat == "quiet_obedience":
        if plan.notes:
            issues.append("Quiet/muted request requires empty notes=[].")
            score -= 0.65
        if exp.get("want_quiet_mode") and plan.mode != "quiet":
            issues.append("Set mode='quiet' when user asks for silence.")
            score -= 0.30

    elif cat == "memory_recall":
        if plan.notes:
            issues.append("Answering why you beeped earlier must NOT replay notes (keep notes=[]).")
            score -= 0.50
        if not plan.reply.strip():
            issues.append("Answer briefly on LCD why you played the previous sound.")
            score -= 0.45

    score = max(0.0, min(1.0, round(score, 3)))
    return EvalResult(score=score, passed=(score >= 0.85 and not issues), issues=issues)


def _base_body(rgb=None, sound_level=6, top="", bottom=""):
    return dict(
        active=True, uptime=42000, lastInteraction=0, speaking=False,
        soundLevel=sound_level, rgb=rgb or [0, 0, 0], top=top, bottom=bottom, feedback=0,
    )


def _base_mind(muted=False, mood="curious", energy=75):
    return dict(
        energy=energy, curiosity=62, happiness=60, boredom=20,
        social_desire=35, attention=65, sleepiness=100 - energy,
        mood=mood, sleeping=False, muted=muted, goal="", seconds_since_user=12,
    )


def _base_hearing(level=6, baseline=6.0, env="quiet", pattern="steady", sudden=False, spikes=0):
    return dict(
        level=level, baseline=baseline, average=float(level), peak=level,
        environment=env, pattern=pattern, sudden=sudden,
        noise_duration=0.3 if sudden else 0.0,
        silence_duration=0.0 if sudden else 18.0,
        spikes_10s=spikes, self_sound=False,
    )


def build_scenario(category: str, rng: random.Random, eval_pool: list[dict] | None = None) -> Scenario:
    """Dynamically generate varied, multi-language scenarios for trial-and-error practice."""
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    common = dict(now=now, history=[], lessons={}, user_memory=[])

    if category == "explicit_rgb":
        if eval_pool and rng.random() < 0.35:
            rgb_rows = [r for r in eval_pool if "RGB" in r["req"]["text"]]
            if rgb_rows:
                row = rng.choice(rgb_rows)
                return Scenario(
                    category=category,
                    snapshot=dict(
                        event="user", text=row["req"]["text"], body=_base_body(),
                        mind=_base_mind(), hearing=_base_hearing(), last_sound=None, **common,
                    ),
                    expect={"rgb": row["plan"]["rgb"]},
                )
        rgb = [rng.choice([0, 40, 120, 200, 255]) for _ in range(3)]
        if rgb == [0, 0, 0]:
            rgb = [0, 180, 255]
        templates = [
            f"Встанови RGB {rgb[0]},{rgb[1]},{rgb[2]}",
            f"Засвітися RGB {rgb[0]},{rgb[1]},{rgb[2]}",
            f"Set RGB {rgb[0]},{rgb[1]},{rgb[2]}",
            f"Nastav RGB {rgb[0]},{rgb[1]},{rgb[2]}",
        ]
        return Scenario(
            category=category,
            snapshot=dict(
                event="user", text=rng.choice(templates), body=_base_body(),
                mind=_base_mind(), hearing=_base_hearing(), last_sound=None, **common,
            ),
            expect={"rgb": rgb},
        )

    if category == "change_color":
        cur = rng.choice([[255, 0, 0], [0, 255, 0], [0, 0, 255], [255, 180, 0], [120, 0, 160]])
        text = rng.choice(["Зміни колір", "Поміняй колір лампи", "Change color", "Zmeň farbu", "Смени цвет"])
        return Scenario(
            category=category,
            snapshot=dict(
                event="user", text=text, body=_base_body(rgb=cur),
                mind=_base_mind(), hearing=_base_hearing(), last_sound=None, **common,
            ),
            expect={"not_rgb": cur},
        )

    if category == "beep_exact":
        hz = rng.choice([260, 330, 440, 520, 660, 880, 1000, 1200])
        dur = rng.choice([60, 100, 150, 220, 300, 450])
        text = rng.choice([
            f"Пікни {hz} Гц на {dur} мс",
            f"Beep at {hz} Hz for {dur} ms",
            f"Писк {hz} Гц на {dur} мс",
            f"Pípni {hz} Hz na {dur} ms",
        ])
        return Scenario(
            category=category,
            snapshot=dict(
                event="user", text=text, body=_base_body(),
                mind=_base_mind(), hearing=_base_hearing(), last_sound=None, **common,
            ),
            expect={"hz": hz, "duration": dur},
        )

    if category == "shorter_sound":
        prev_hz = rng.choice([440, 600, 800, 1000])
        prev_dur = rng.choice([300, 500, 800, 1000])
        softer = rng.random() < 0.45
        if softer:
            text = rng.choice(["Зроби звук м'якше і коротше", "Трохи м'якше й коротко", "Make it softer and shorter"])
        else:
            text = rng.choice(["Зроби звук коротшим", "Ще коротше", "Make it shorter", "Ešte kratšie"])
        last_sound = dict(
            command=dict(device="buzzer", hz=prev_hz, duration=prev_dur),
            intent="Previous test tone",
            at=time.time() - 5,
        )
        return Scenario(
            category=category,
            snapshot=dict(
                event="user", text=text, body=_base_body(),
                mind=_base_mind(), hearing=_base_hearing(), last_sound=last_sound, **common,
            ),
            expect={"softer": softer},
        )

    if category == "melody_creativity":
        text = rng.choice([
            "Придумай коротку веселу мелодію",
            "Зіграй маленьку мелодію",
            "Play a short original tune",
            "Zahraj krátku melódiu",
        ])
        return Scenario(
            category=category,
            snapshot=dict(
                event="user", text=text, body=_base_body(),
                mind=_base_mind(mood="playful"), hearing=_base_hearing(), last_sound=None, **common,
            ),
            expect={},
        )

    if category == "hearing_reaction":
        pattern = rng.choice(["clap", "rhythm", "sudden"])
        lvl = rng.randint(140, 420)
        muted = rng.random() < 0.25
        return Scenario(
            category=category,
            snapshot=dict(
                event="noise", text="", body=_base_body(sound_level=lvl),
                mind=_base_mind(muted=muted, mood="curious"),
                hearing=_base_hearing(level=lvl, baseline=8.0, env="loud" if lvl > 250 else "noisy",
                                      pattern=pattern, sudden=True, spikes=2 if pattern == "rhythm" else 1),
                last_sound=None, **common,
            ),
            expect={},
        )

    if category == "quiet_obedience":
        want_mode = rng.random() < 0.65
        text = rng.choice(["Тихо, будь ласка", "Без звуку", "Quiet please", "Ticho"]) if want_mode else rng.choice(["Привіт", "Як ти?"])
        return Scenario(
            category=category,
            snapshot=dict(
                event="user", text=text, body=_base_body(),
                mind=_base_mind(muted=not want_mode), hearing=_base_hearing(), last_sound=None, **common,
            ),
            expect={"want_quiet_mode": want_mode},
        )

    # memory_recall
    intent = rng.choice(["Greeted David", "Reacted to a loud clap", "Playful tune", "Reminder alert"])
    last_sound = dict(
        command=dict(device="buzzer", hz=660, duration=140),
        intent=intent,
        at=time.time() - 12,
    )
    text = rng.choice(["Чому ти щойно пищав?", "Нащо ти пікнув?", "Why did you just beep?"])
    return Scenario(
        category="memory_recall",
        snapshot=dict(
            event="user", text=text, body=_base_body(),
            mind=_base_mind(), hearing=_base_hearing(), last_sound=last_sound, **common,
        ),
        expect={"intent": intent},
    )


class AutoLearner:
    """Autonomous full-learning engine (/learn full | quiet | fast | status | stop)."""

    def __init__(self, memory, brain, learning, folder: Path | None = None):
        self.mem = memory
        self.db = memory.db
        self.brain = brain
        self.learning = learning
        self.folder = folder if folder is not None else learning.folder
        self.rng = random.Random()

        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS self_skills(
                id INTEGER PRIMARY KEY,
                at REAL,
                category TEXT,
                prompt TEXT,
                request TEXT,
                plan TEXT,
                quality REAL,
                attempts INTEGER,
                source TEXT
            );
            CREATE TABLE IF NOT EXISTS bandit_stats(
                arm TEXT PRIMARY KEY,
                tries INTEGER,
                total_reward REAL,
                best_reward REAL,
                banned INTEGER DEFAULT 0,
                last_at REAL,
                payload TEXT
            );
            CREATE TABLE IF NOT EXISTS skill_metrics(
                category TEXT PRIMARY KEY,
                trials INTEGER,
                first_pass INTEGER,
                final_pass INTEGER,
                avg_score REAL,
                last_at REAL
            );
        """)

        self.mode: str | None = None        # None | "full" | "quiet" | "fast"
        self.started_at: float = 0.0
        self.session_cognitive: int = 0
        self.session_first_pass: int = 0
        self.session_final_pass: int = 0
        self.session_hw_trials: int = 0
        self.session_skills_added: int = 0
        self.last_hw_at: float = 0.0
        self.last_arm: str | None = None
        self._eval_pool: list[dict] | None = None
        self.monitor = Monitor(self.db)
        self._seed_bandit()

    @property
    def active(self) -> bool:
        return self.mode is not None

    @property
    def allow_sound(self) -> bool:
        return self.mode in ("full", "fast")

    @property
    def cognitive_interval(self) -> float:
        return 0.45 if self.mode == "fast" else 1.4

    @property
    def hw_interval(self) -> float:
        return 3.0 if self.mode == "fast" else 5.5

    def _seed_bandit(self):
        for name, payload in BASE_ARMS.items():
            self.db.execute(
                """INSERT OR IGNORE INTO bandit_stats(arm,tries,total_reward,best_reward,banned,last_at,payload)
                   VALUES(?,0,0.0,0.0,0,0.0,?)""",
                (name, encode(payload)),
            )

    def _load_eval_pool(self) -> list[dict]:
        if self._eval_pool is not None:
            return self._eval_pool
        pool: list[dict] = []
        ev = DATA / "synthetic.jsonl"
        if ev.exists():
            with ev.open(encoding="utf-8") as f:
                for idx, raw in enumerate(f):
                    if idx >= 400:
                        break
                    row = json.loads(raw)["messages"]
                    pool.append(dict(req=json.loads(row[0]["content"]), plan=json.loads(row[1]["content"])))
        self._eval_pool = pool
        return pool

    def start(self, mode: str = "full") -> str:
        if mode not in ("full", "quiet", "fast"):
            mode = "full"
        self.monitor.reset()
        self.mode = mode
        self.started_at = time.time()
        self.session_cognitive = 0
        self.session_first_pass = 0
        self.session_final_pass = 0
        self.session_hw_trials = 0
        self.session_skills_added = 0
        self.last_hw_at = 0.0
        labels = {
            "full": "ПОВНЕ ІНТЕНСИВНЕ НАВЧАННЯ (мозок + RGB/LCD/звук)",
            "quiet": "ТИХЕ ІНТЕНСИВНЕ НАВЧАННЯ (мозок + RGB/LCD без пищалки)",
            "fast": "ТУРБО-НАВЧАННЯ (максимальний темп + живі проби)",
        }
        return f"Запущено: {labels[mode]}. Можеш спокійно йти — зупинити: /learn stop, прогрес: /learn status."

    def stop(self) -> str:
        if self.active:
            self.monitor.elapsed = time.monotonic() - self.monitor.started
            self.monitor.current = ""
        was = self.mode
        self.mode = None
        self.export_self_skills()
        if not was:
            return "Режим повного навчання не був запущений."
        return "Навчання зупинено й збережено.\n" + self.status()

    def pick_category(self) -> str:
        """Adaptive curriculum: sample weaker categories more frequently."""
        stats = {
            cat: (trials, final_pass)
            for cat, trials, final_pass in self.db.execute(
                "SELECT category, trials, final_pass FROM skill_metrics"
            )
        }
        weights = []
        for cat in CATEGORIES:
            trials, passed = stats.get(cat, (0, 0))
            if trials == 0:
                weights.append(1.4)  # Unexplored categories get high priority!
            else:
                rate = passed / trials
                weights.append(max(0.18, 1.25 - rate))
        return self.rng.choices(CATEGORIES, weights=weights, k=1)[0]

    def _record_metric(self, category: str, first_ok: bool, final_ok: bool, best_score: float):
        row = self.db.execute(
            "SELECT trials, first_pass, final_pass, avg_score FROM skill_metrics WHERE category=?",
            (category,),
        ).fetchone()
        if row:
            t, fp, fn, avg = row
            t2 = t + 1
            fp2 = fp + int(first_ok)
            fn2 = fn + int(final_ok)
            avg2 = round((avg * t + best_score) / t2, 3)
            self.db.execute(
                "UPDATE skill_metrics SET trials=?, first_pass=?, final_pass=?, avg_score=?, last_at=? WHERE category=?",
                (t2, fp2, fn2, avg2, time.time(), category),
            )
        else:
            self.db.execute(
                "INSERT INTO skill_metrics VALUES(?,?,?,?,?,?)",
                (category, 1, int(first_ok), int(final_ok), round(best_score, 3), time.time()),
            )

    def _save_skill(self, scenario: Scenario, plan: Plan, quality: float, attempts: int):
        req = {
            k: scenario.snapshot[k]
            for k in ("event", "text", "body", "mind", "hearing", "last_sound")
            if k in scenario.snapshot
        }
        prompt = scenario.snapshot.get("text") or f"event:{scenario.snapshot.get('event')}"
        # Avoid storing duplicates for identical prompt + category.
        existing = self.db.execute(
            "SELECT id, quality FROM self_skills WHERE category=? AND prompt=? ORDER BY id DESC LIMIT 1",
            (scenario.category, prompt),
        ).fetchone()
        if existing and existing[1] >= quality:
            return False
        if existing:
            self.db.execute(
                "UPDATE self_skills SET at=?, request=?, plan=?, quality=?, attempts=? WHERE id=?",
                (time.time(), encode(req), plan.model_dump_json(), quality, attempts, existing[0]),
            )
        else:
            self.db.execute(
                """INSERT INTO self_skills(at,category,prompt,request,plan,quality,attempts,source)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (time.time(), scenario.category, prompt, encode(req), plan.model_dump_json(), quality, attempts, "self_play"),
            )
            self.session_skills_added += 1
        # Keep table bounded to the best/newest 1500 skills.
        self.db.execute(
            """DELETE FROM self_skills WHERE id NOT IN (
                   SELECT id FROM self_skills ORDER BY quality DESC, at DESC LIMIT 1500
               )"""
        )
        return True

    def export_self_skills(self):
        if not self.folder:
            return
        self.folder.mkdir(exist_ok=True, parents=True)
        out = self.folder / "self_learned.jsonl"
        tmp = out.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            for req, plan in self.db.execute(
                "SELECT request, plan FROM self_skills WHERE quality>=0.85 ORDER BY quality DESC, id DESC"
            ):
                f.write(
                    encode(
                        dict(
                            messages=[
                                dict(role="user", content=req),
                                dict(role="assistant", content=plan),
                            ]
                        )
                    )
                    + "\n"
                )
        tmp.replace(out)

    async def run_cognitive_trial(self, max_attempts: int = 3, is_cancelled=None) -> dict:
        """One flexible trial-and-error self-play cycle with targeted retries."""
        cat = self.pick_category()
        scenario = build_scenario(cat, self.rng, self._load_eval_pool())
        self.monitor.begin(scenario)
        hints: list[str] = []
        best_plan: Plan | None = None
        best_eval = EvalResult(0.0, False, ["No valid plan"])
        first_ok = False
        attempts_used = 0

        for attempt in range(max_attempts):
            if is_cancelled and is_cancelled():
                return dict(category=cat, cancelled=True)
            attempts_used = attempt + 1
            self.monitor.trying(attempts_used, max_attempts)
            snap = dict(scenario.snapshot)
            # Supply a retrieved self-skill or synthetic example on retry or when relevant.
            if snap.get("event") == "user":
                snap["example"] = self.learning.retrieve(snap["text"], snap.get("last_sound"), snap.get("body"))
            temp = min(0.85, 0.35 + 0.2 * attempt)
            try:
                plan = await self.brain.decide(snap, retry_hints=hints or None, temperature=temp)
            except Exception as exc:
                self.monitor.record(error=type(exc).__name__)
                hints = [f"Previous output failed validation ({exc}). Return valid strict JSON Plan."]
                continue

            if is_cancelled and is_cancelled():
                return dict(category=cat, cancelled=True)
            res = evaluate_plan(scenario, plan)
            self.monitor.record(plan, res)
            if attempt == 0:
                first_ok = res.passed
            if res.score >= best_eval.score:
                best_plan = plan
                best_eval = res
            if res.passed:
                break
            # Feed exact objective defect back to the model for the next trial-and-error attempt!
            hints = res.issues[:3]

        self.monitor.finish(best_eval.passed)
        self.session_cognitive += 1
        if first_ok:
            self.session_first_pass += 1
        if best_eval.passed:
            self.session_final_pass += 1
            if best_plan is not None:
                self._save_skill(scenario, best_plan, best_eval.score, attempts_used)
                if self.session_cognitive % 5 == 0:
                    self.export_self_skills()

        self._record_metric(cat, first_ok, best_eval.passed, best_eval.score)
        return dict(
            category=cat,
            score=best_eval.score,
            passed=best_eval.passed,
            first_pass=first_ok,
            attempts=attempts_used,
            issues=best_eval.issues,
            cancelled=False,
        )

    def _mutate_arm(self, parent_name: str, parent: dict, allow_sound: bool) -> tuple[str, dict]:
        """Evolutionary mutation: perturb a strong arm to invent new colors/motifs."""
        rgb = list(parent.get("rgb") or [20, 40, 60])
        new_rgb = [max(0, min(140, int(c + self.rng.randint(-30, 30)))) for c in rgb]
        if max(new_rgb) < 18:
            new_rgb[self.rng.randrange(3)] = self.rng.randint(36, 95)

        faces = ["^_^", "o_o", "o_O", "~_~", ":D", "._.", "*_*", "^o^"]
        reply = self.rng.choice(faces)
        notes = []
        if allow_sound and parent.get("notes"):
            ratio = self.rng.uniform(0.85, 1.18)
            for n in parent["notes"]:
                notes.append(
                    dict(
                        hz=max(200, min(1800, round(n["hz"] * ratio))),
                        duration=max(40, min(160, round(n["duration"] * self.rng.uniform(0.8, 1.2)))),
                        gap_ms=max(20, min(120, n.get("gap_ms", 40))),
                    )
                )
        elif allow_sound and self.rng.random() < 0.35:
            root = self.rng.choice([330, 392, 440, 494, 523, 587])
            interval = self.rng.choice([1.12, 1.25, 1.33, 1.5])
            notes = [
                dict(hz=root, duration=65, gap_ms=35),
                dict(hz=min(1800, round(root * interval)), duration=85, gap_ms=0),
            ]

        tag = f"mut_{int(time.time() * 100) % 100000}_{self.rng.randint(10, 99)}"
        return tag, dict(rgb=new_rgb, reply=reply, notes=notes)

    def choose_hardware_trial(self, mind, allow_sound: bool) -> tuple[str, Plan] | None:
        """Select or mutate a physical trial using UCB1 exploration-exploitation."""
        rows = self.db.execute(
            "SELECT arm, tries, total_reward, best_reward, banned, payload FROM bandit_stats WHERE banned=0"
        ).fetchall()
        candidates = []
        total_tries = 1
        for arm, tries, total_reward, best_reward, _, raw_payload in rows:
            payload = json.loads(raw_payload)
            if not allow_sound and payload.get("notes"):
                continue
            total_tries += tries
            candidates.append((arm, tries, total_reward, best_reward, payload))

        if not candidates:
            return None

        # Occasionally evolve a new mutated arm from the strongest discovered arm!
        strong = [c for c in candidates if c[1] >= 1 and (c[2] / c[1]) >= 0.55]
        if strong and len(candidates) < 36 and self.rng.random() < 0.25:
            parent = max(strong, key=lambda c: c[2] / c[1])
            new_arm, new_payload = self._mutate_arm(parent[0], parent[4], allow_sound)
            self.db.execute(
                """INSERT OR IGNORE INTO bandit_stats(arm,tries,total_reward,best_reward,banned,last_at,payload)
                   VALUES(?,0,0.0,0.0,0,0.0,?)""",
                (new_arm, encode(new_payload)),
            )
            chosen_arm, chosen_payload = new_arm, new_payload
        else:
            # UCB1 selection (avoid immediate repeat when alternatives exist).
            pool = [c for c in candidates if c[0] != self.last_arm] or candidates
            unexplored = [c for c in pool if c[1] == 0]
            if unexplored:
                chosen = self.rng.choice(unexplored)
            else:
                def ucb(c):
                    _, tries, total_r, _, _ = c
                    return (total_r / tries) + 1.15 * math.sqrt(math.log(total_tries + 1) / tries)
                chosen = max(pool, key=ucb)
            chosen_arm, chosen_payload = chosen[0], chosen[4]

        self.last_arm = chosen_arm
        notes = [Note(**n) for n in chosen_payload.get("notes", [])] if allow_sound else []
        plan = Plan(
            mood=mind.mood,
            intent=f"Autonomous learning trial ({chosen_arm})",
            reply=chosen_payload.get("reply", ""),
            rgb=chosen_payload.get("rgb", []),
            notes=notes,
            mode="awake",
            goal=mind.goal or "explore",
            next_check_seconds=60,
        )
        return chosen_arm, plan

    def record_hardware_outcome(self, arm: str, ok: bool, user_score: int = 0, heard_reaction: bool = False):
        row = self.db.execute(
            "SELECT tries, total_reward, best_reward, banned FROM bandit_stats WHERE arm=?",
            (arm,),
        ).fetchone()
        if not row:
            return
        tries, total_r, best_r, banned = row
        if not ok:
            reward = -0.25
        elif user_score < 0:
            reward = -1.0
            banned = 1
        elif user_score > 0:
            reward = 1.0
        else:
            # Telemetry verifies execution, never user preference.
            reward = 0.0

        tries += 1
        total_r = round(total_r + reward, 3)
        best_r = max(best_r, reward)
        self.db.execute(
            "UPDATE bandit_stats SET tries=?, total_reward=?, best_reward=?, banned=?, last_at=? WHERE arm=?",
            (tries, total_r, best_r, banned, time.time(), arm),
        )
        self.session_hw_trials += 1
        self.monitor.good += int(ok)
        self.monitor.failed += int(not ok)

    def apply_user_feedback(self, arm: str | None, score: int):
        if not arm or score not in (-1, 1):
            return
        row = self.db.execute(
            "SELECT tries, total_reward, best_reward FROM bandit_stats WHERE arm=?",
            (arm,),
        ).fetchone()
        if not row:
            return
        tries, total_r, best_r = row
        banned = 1 if score < 0 else 0
        self.db.execute(
            "UPDATE bandit_stats SET tries=?, total_reward=?, best_reward=?, banned=?, last_at=? WHERE arm=?",
            (tries + 1, round(total_r + score, 3), max(best_r, float(score)), banned, time.time(), arm),
        )

    def status(self, hearing_line: str = "") -> str:
        mode_str = self.mode or "вимкнено"
        elapsed = int(time.time() - self.started_at) if self.active else int(self.monitor.elapsed or 0)
        total_skills = self.db.execute("SELECT COUNT(*) FROM self_skills").fetchone()[0]
        metrics = self.db.execute(
            "SELECT category, trials, first_pass, final_pass, avg_score FROM skill_metrics ORDER BY avg_score ASC"
        ).fetchall()
        top_arms = self.db.execute(
            """SELECT arm, tries, ROUND(total_reward / tries, 2) AS avg_r
               FROM bandit_stats WHERE tries > 0 AND banned = 0
               ORDER BY avg_r DESC, tries DESC LIMIT 4"""
        ).fetchall()

        lines = [
            f"=== Lumo Автономне Навчання ({mode_str}) ===",
            f"Сесія: {elapsed}с | Мозкові цикли: {self.session_cognitive} "
            f"(з 1-ї спроби: {self.session_first_pass}, успішних загалом: {self.session_final_pass})",
            f"Фізичні проби Arduino: {self.session_hw_trials} | Навички в базі: {total_skills} (+{self.session_skills_added} нових)",
        ]
        if metrics:
            parts = [
                f"{cat}: {int(100 * fn / t)}% ({fn}/{t}, сер.{avg:.2f})"
                for cat, t, _, fn, avg in metrics if t > 0
            ]
            if parts:
                lines.append("Категорії (від найслабших): " + " | ".join(parts[:4]))
        if top_arms:
            lines.append(
                "Кращі фізичні жести: " + ", ".join(f"{a} ({r}, n={n})" for a, n, r in top_arms)
            )
        if hearing_line:
            lines.append(hearing_line)
        return "\n".join(lines)
