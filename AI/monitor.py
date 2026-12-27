"""Training telemetry. Only synthetic tasks are recorded, not conversation text."""
import json
import sys
import time

NAMES = dict(explicit_rgb="Точний RGB", change_color="Зміна кольору",
             beep_exact="Частота й тривалість", shorter_sound="Скорочення звуку",
             melody_creativity="Різноманітність нот", hearing_reaction="Реакція на шум",
             quiet_obedience="Дотримання тиші", memory_recall="Пам’ять про звук")


def clean(value):
    return " ".join("".join(c if c.isprintable() else " " for c in str(value)).split())


def rate(n, total):
    return f"{n}/{total} ({n / total:.0%})" if total else "—"


def stamp():
    return time.strftime("%H:%M:%S")


def summary(plan):
    parts = []
    if plan.rgb:
        parts.append("RGB " + ",".join(map(str, plan.rgb)))
    if plan.notes:
        parts.append("звук " + ", ".join(f"{n.hz} Гц × {n.duration} мс" for n in plan.notes[:3]))
    if plan.reply:
        parts.append("LCD " + clean(plan.reply)[:32])
    return " · ".join(parts) or "без дій"


class Monitor:
    def __init__(self, db):
        self.db = db
        db.execute("""CREATE TABLE IF NOT EXISTS practice_log(
            id INTEGER PRIMARY KEY, at REAL, category TEXT, exercise TEXT,
            attempts TEXT, passed INTEGER, duration REAL)""")
        self.visible = None
        self.reset()

    def reset(self):
        self.current = ""
        self.last = ""
        self.hardware = ""
        self.good = self.failed = 0
        self.started = time.monotonic()
        self.elapsed = None
        self.attempts = []

    def begin(self, scenario):
        self.category = scenario.category
        self.exercise = clean(scenario.snapshot.get("text") or "Сплеск шуму")[:140]
        self.attempts = []
        self.since = time.monotonic()

    def trying(self, number, limit):
        self.current = f"{NAMES.get(self.category, self.category)} · {number}/{limit} · {self.exercise}"

    def record(self, plan=None, result=None, error=None):
        issue = clean(error or (" / ".join(result.issues) if result else ""))[:240]
        self.attempts.append(dict(action=summary(plan) if plan else "без плану",
                                  issue=issue, passed=bool(result and result.passed)))
        if issue:
            self.last = "Перевірка · " + issue

    def finish(self, passed):
        elapsed = time.monotonic() - self.since
        self.db.execute("INSERT INTO practice_log(at,category,exercise,attempts,passed,duration) VALUES(?,?,?,?,?,?)",
                        (time.time(), self.category, self.exercise, json.dumps(self.attempts, ensure_ascii=False),
                         int(passed), elapsed))
        result = "успіх" if passed else "невдача"
        self.last = f"{stamp()} · {NAMES.get(self.category, self.category)} · {result} · спроб {len(self.attempts)} · {elapsed:.1f} с"
        self.current = ""

    def history(self):
        rows = self.db.execute("SELECT at,category,exercise,attempts,passed,duration FROM practice_log ORDER BY id DESC LIMIT 5")
        lines = []
        for at, cat, task, attempts, ok, duration in rows:
            date = time.strftime("%d.%m %H:%M:%S", time.localtime(at))
            lines.append(f"{date}  {NAMES.get(cat, cat)} · {duration:.1f} с · {'успіх' if ok else 'невдача'} · {task}")
            for i, step in enumerate(json.loads(attempts), 1):
                lines.append(f"  {i}. {step['action']} · " + ("OK" if step["passed"] else step["issue"] or "не пройдено"))
        return "\n".join(lines) or "Ще немає завершених вправ у новому журналі."

    def totals(self):
        lines = ["За весь час · вправа / одразу / після всіх спроб"]
        for cat, n, first, final in self.db.execute(
                "SELECT category,trials,first_pass,final_pass FROM skill_metrics ORDER BY final_pass*1.0/trials"):
            lines.append(f"{NAMES.get(cat,cat)}   {rate(first,n)}   {rate(final,n)}")
        return "\n".join(lines) if len(lines) > 1 else "Статистики вправ ще немає."

    def lines(self, pet):
        t = pet.learner
        n, first, ok = t.session_cognitive, t.session_first_pass, t.session_final_pass
        elapsed = int(self.elapsed if self.elapsed is not None else time.monotonic()-self.started)
        mode = t.mode or "звичайний режим"
        if not pet.active:
            mode += " · пауза, плата вимкнена" if pet.body else " · очікую state"
        elif pet.mind.muted:
            mode += " · тиша"
        job = self.current or ("фізична проба" if pet.training_output else "відповідь" if pet.busy else "очікування")
        yield f"LUMO  {mode} · {elapsed//60:02}:{elapsed%60:02} · вправ {n} · нових прикладів {t.session_skills_added}"
        yield f"Одразу {rate(first,n)} · виправлено {ok-first} · невдалих {n-ok} · загалом {rate(ok,n)}"
        yield "Зараз    " + job
        yield "Останнє  " + (self.last or "—")
        yield f"Проби    OK {self.good} · збоїв {self.failed} · {self.hardware or '—'}"
        if pet.active:
            h = pet.hearing
            yield f"Плата    RGB {pet.body['rgb']} · мікрофон {h.level} · пік {h.peak} · " + (
                "звучить" if pet.channels.playing_sound or pet.body["speaking"] else "пищалка мовчить")

    async def read(self, pet):
        import asyncio
        if getattr(self, "plain", False) or not sys.stdin.isatty() or not sys.stdout.isatty():
            return await asyncio.to_thread(input, "You: ")
        from prompt_toolkit import PromptSession
        from prompt_toolkit.application import get_app
        from prompt_toolkit.patch_stdout import patch_stdout
        from prompt_toolkit.utils import get_cwidth
        if not hasattr(self, "terminal"):
            try:
                self.terminal = PromptSession()
            except Exception as exc:
                if type(exc).__name__ != "NoConsoleScreenBufferError":
                    raise
                self.plain = True
                print("Термінал без живої панелі. Використовуй /stats і /history.")
                return await asyncio.to_thread(input, "You: ")

        def render():
            app = get_app()
            result = []
            if not app.is_done and (pet.learner.active if self.visible is None else self.visible):
                size = app.output.get_size()
                for i, row in enumerate(self.lines(pet)):
                    if i >= size.rows - 3:
                        break
                    while row and get_cwidth(row) >= size.columns:
                        row = row[:-1]
                    result.append(("bold fg:ansicyan" if i == 0 else "", row + "\n"))
            return result + [("bold", "You: ")]
        with patch_stdout():
            return await self.terminal.prompt_async(render, refresh_interval=.5)

