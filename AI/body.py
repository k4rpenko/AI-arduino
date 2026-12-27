"""Shared wire contract. Only these commands can reach the board."""
import json
import re
from textwrap import wrap
from unidecode import unidecode


def integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"Expected integer {low}..{high}")
    return value


def line(text):
    if not isinstance(text, str):
        raise ValueError("Invalid LCD text")
    return "".join(c if ' ' <= c <= '~' else ' ' for c in unidecode(text))


def lcd_text(text):
    return re.sub(r"(?<!_)[.…]+(?=\s|$)", "", text).strip()


def screens(text):
    rows = wrap(line(lcd_text(text)), width=16)
    return [dict(device="lcd", top=a, bottom=b)
            for a, b in zip(rows[::2], (rows + [""])[1::2])]


def prepare(cmd):
    device = cmd.get("device")
    out = dict(device=device)
    if device == "rgb":
        for key in ("red", "green", "blue"):
            out[key] = integer(cmd.get(key), 0, 255)
    elif device == "lcd":
        for key in ("top", "bottom"):
            out[key] = line(cmd.get(key, ""))[:16]
    elif device == "buzzer":
        out["hz"] = integer(cmd.get("hz"), 100, 5000)
        out["duration"] = integer(cmd.get("duration"), 10, 3000)
    elif device not in ("state", "stop"):
        raise ValueError("Unknown device")
    return out


def parse_state(raw):
    s = json.loads(raw)
    if not isinstance(s, dict) or any(type(s.get(k)) is not bool for k in ("active", "speaking")):
        raise ValueError("Invalid body flags")
    for k in ("uptime", "lastInteraction"):
        integer(s.get(k), 0, 4294967295)
    integer(s.get("soundLevel"), 0, 1023)
    if not isinstance(s.get("rgb"), list) or len(s["rgb"]) != 3:
        raise ValueError("Invalid RGB")
    for n in s["rgb"]:
        integer(n, 0, 255)
    for k in ("top", "bottom"):
        if line(s.get(k)) != s[k] or len(s[k]) > 16:
            raise ValueError("Invalid display")
    if "feedback" in s:
        integer(s["feedback"], -1, 1)
    return {"feedback": s.get("feedback", 0), **{k: s[k] for k in ("active", "speaking", "uptime", "lastInteraction",
                              "soundLevel", "rgb", "top", "bottom")}}
