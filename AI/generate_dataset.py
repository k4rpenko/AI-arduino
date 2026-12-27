"""Reproducible, hardware-free synthetic examples. No user DB access."""
from companion import Plan, Note, commands
from learning import DATA, encode

LANG = [
    ("Пікни {h} Гц на {d} мс", "Зроби звук коротшим", "Зміни колір", "Встанови RGB {rgb}"),
    ("Beep at {h} Hz for {d} ms", "Make it shorter", "Change color", "Set RGB {rgb}"),
    ("Пікни на частоті {h} Гц протягом {d} мс", "Ще коротше", "Зміни колір", "Засвітися RGB {rgb}"),
    ("Писк {h} Гц на {d} мс", "Сделай короче", "Смени цвет", "Установи RGB {rgb}"),
    ("Pípni {h} Hz na {d} ms", "Ešte kratšie", "Zmeň farbu", "Nastav RGB {rgb}"),
]


def generate(dest=DATA):
    dest.mkdir(exist_ok=True, parents=True)
    seen = set()
    counts = [0, 0]
    with (dest / "synthetic.jsonl").open("w", encoding="utf-8") as train, \
         (dest / "evaluation.jsonl").open("w", encoding="utf-8") as test:
        for i in range(600):
            # Hold out complete parameter sets across every language.
            h = 250 + (i % 30) * 25
            d = 60 + (i // 30) * 20
            rgb = [i % 16 * 16, (i // 16) % 16 * 16, 40 + i // 256 * 60]
            for phrases in LANG:
                for k, phrase in enumerate(phrases):
                    text = phrase.format(h=h, d=d, rgb=",".join(map(str, rgb)))
                    req = dict(event="user", text=text)
                    color, notes = [], []
                    if k < 2:
                        if k == 1:
                            req["last_sound"] = dict(command=dict(device="buzzer", hz=h, duration=d))
                        notes = [Note(hz=h, duration=d if k == 0 else d // 2, gap_ms=0)]
                    elif k == 2:
                        req["body"] = {"rgb": rgb}
                        color = [rgb[1], rgb[2], rgb[0]]
                        if color == rgb:
                            color = [30, 60, 90]
                    else:
                        color = rgb
                    raw = encode(req)
                    if raw in seen:
                        continue
                    seen.add(raw)
                    plan = Plan(mood="calm", intent=["Play requested tone", "Shorten last tone",
                                "Choose another color", "Set requested RGB"][k],
                                reply="", rgb=color, notes=notes, mode="awake", goal="",
                                next_check_seconds=90)
                    commands(plan, False)
                    pair = [dict(role="user", content=raw),
                            dict(role="assistant", content=plan.model_dump_json())]
                    hold = int(i % 10 == 9)
                    (train, test)[hold].write(encode(dict(messages=pair)) + "\n")
                    counts[hold] += 1
    print("train, evaluation:", *counts)


if __name__ == "__main__":
    generate()
