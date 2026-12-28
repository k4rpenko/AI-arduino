# Lumo · AI Arduino

[![Last commit](https://img.shields.io/github/last-commit/k4rpenko/AI-arduino?logo=github)](https://github.com/k4rpenko/AI-arduino/commits/main)
![Board](https://img.shields.io/badge/board-Arduino%20Uno%20%28ATmega328P%29-00878F?logo=arduino&logoColor=white)
![Serial](https://img.shields.io/badge/serial-115200%20baud%20JSON-4B5563)

![Python](https://img.shields.io/badge/Python-3.15-3776AB?logo=python&logoColor=white)
![C++](https://img.shields.io/badge/C%2B%2B-firmware-00599C?logo=cplusplus&logoColor=white)
![PlatformIO](https://img.shields.io/badge/PlatformIO-AVR-F5822A?logo=platformio&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-qwen3%3A1.7b-111827?logo=ollama&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-2.4-6366F1)
![SQLite](https://img.shields.io/badge/SQLite-memory-003B57?logo=sqlite&logoColor=white)

**Lumo** is an autonomous desktop AI companion powered by a local LLM (`qwen3:1.7b` via Ollama) that expresses itself on an **Arduino Uno** through a 16×2 I²C LCD, an RGB LED, and a passive buzzer — reacting to console messages, ambient microphone levels, and its own internal state.

> [!NOTE]
> **Authorship:** I wrote all the C++ firmware in [`src/`](src/) and AI generated the Python companion code in [`AI/`](AI/).

## Hardware Showcase

<table>
  <tr>
    <td width="50%" align="center">
      <img src="./photo_2026-12-28_00-19-44.jpg" alt="Arduino Uno wired to breadboard with buttons, analog microphone, passive buzzer, RGB LED, and 16x2 I2C LCD" width="100%" />
      <br />
      <sub>Desktop prototype: Arduino Uno, breadboard (buttons, mic, buzzer, RGB LED) &amp; I²C LCD 1602</sub>
    </td>
    <td width="50%" align="center">
      <img src="./photo_2026-12-28_00-19-45.jpg" alt="Backlit 16x2 LCD displaying Lumo's response: Ne chuyu i ne bachyu!" width="100%" />
      <br />
      <sub>Live LCD response: <code>Ne chuyu i ne bachyu!</code></sub>
    </td>
  </tr>
</table>

## Architecture

```mermaid
flowchart LR
    User["Console / User Input"] --> AI["AI/ Python Companion<br/>Ollama qwen3:1.7b · MCP · Trainer"]
    AI <--> DB[("SQLite lumo.db<br/>memory · ratings · skills")]
    AI <-->|"PySerial 115200 baud<br/>JSON lines"| Uno["Arduino Uno<br/>ATmega328P · C++ Firmware"]
    Uno --> LCD["LCD 1602 I2C"]
    Uno --> RGB["RGB LED"]
    Uno --> Buzzer["Passive Buzzer"]
    Mic["Analog Microphone A0"] --> Uno
    Btn["Buttons D2 / D4"] --> Uno
```

- **`src/`** — C++ firmware for Arduino Uno (`ATmega328P`, 16 MHz, 2 KB SRAM) built with PlatformIO, `ArduinoJson 6`, and `LiquidCrystal_I2C`.
- **`AI/`** — Python 3.15 companion using local **Ollama** (`qwen3:1.7b`), asynchronous device control via **MCP** and **PySerial**, real-time sound amplitude analysis (`hearing.py`), parallel output channels (`channels.py`), proactive initiative (`initiative.py`), and self-practice (`trainer.py`).
- **`AI/lumo.db`** — local SQLite store for memory, user ratings, episodes, and training logs (excluded from Git along with `AI/data/`).

## Wiring

| Component | Uno Pins | Notes |
|---|---|---|
| Button 1 | `D2` → `GND` | Toggles command processing, `INPUT_PULLUP` |
| Button 2 | `D4` → `GND` | `INPUT_PULLUP`, reserved for future feedback action |
| RGB LED | `R → D5`, `G → D6`, `B → D9` | Common cathode to `GND`, one 330 Ω resistor per channel |
| Passive buzzer | `D8`, `GND` | 100–5000 Hz |
| Analog microphone | `AO → A0` | Peak-to-peak ADC reading, `0`–`1023` |
| LCD 1602 I²C | `SDA → A4`, `SCL → A5` | Address `0x27`, two rows of 16 ASCII characters |

## Setup

Install **Python**, **PlatformIO CLI**, and **Ollama**, then connect the Arduino Uno via USB and close any open Serial Monitor.

Run these commands in PowerShell from the project root:

```powershell
pio run -e uno -t upload
python -m pip install -r AI/requirements.txt
ollama pull qwen3:1.7b
python AI/generate_dataset.py
python AI/AI.py
```

- Re-run `pio run -e uno -t upload` after C++ firmware changes.
- Generate the synthetic dataset once; on subsequent runs, launch only `python AI/AI.py`.
- If automatic port detection fails, set your Uno's COM port explicitly before launch:
  ```powershell
  $env:ARDUINO_PORT = "COM5"
  python AI/AI.py
  ```

## Controls

| Input at `You:` | Action |
|---|---|
| `quiet` / `unmute` | Enable or disable quiet mode |
| `+` / `-` | Rate the last completed action within 90 seconds |
| `/hear` | Show current microphone level, baseline, and peak |
| `/learn full` / `/learn fast` / `/learn quiet` | Start standard, accelerated, or silent self-training |
| `/learn status` / `/learn stop` | Inspect progress or stop the training session |
| `/stats` / `/history` | Show category totals or the last five exercises |
| `/live` / `/live off` / `/live auto` | Show, hide, or auto-display the live status panel |
| `/trials off` / `/trials on` / `/trials sound` | Configure autonomous color/sound trials |
| `/social active` / `/social normal` / `/social off` | Control proactive conversation initiative |
| `exit` | Close the application |

## Learning & Adaptation

Lumo validates each generated action plan, retries up to three times with corrective feedback on failure, and saves passing examples into SQLite (`self_skills`) and `AI/data/self_learned.jsonl` for few-shot retrieval in future turns. User ratings are stored separately and Qwen's base model weights remain unchanged.

### Training Snapshot · `2026-12-27 20:50`

| Exercises | First pass | Passed after retries | Failed | Pass rate | Saved examples |
|---:|---:|---:|---:|---:|---:|
| 565 | 177 | 107 | 281 | 50.3% | 62 |

## Serial Protocol

- USB serial at **115200 baud**, one JSON object per line terminated by `LF` (`\n`).
- `rgb`, `lcd`, `buzzer`, and `stop` return `OK` or `ERR ...`.
- `{"device":"state"}` returns a single-line JSON snapshot of controller telemetry.
- Full protocol specification and AI internals: [`AI/README.md`](AI/README.md).

## Current Firmware Limitations

- `D2` pauses all serial input, including `state` requests, which can cause `ERR No ACK`.
- Buffered commands may run when processing resumes; resetting the Uno re-enables commands.
- The microphone samples only during command processing and can miss brief sounds.
- Lumo measures sound amplitude rather than recognizing speech, locating sources, or measuring decibels.
- Firmware does not yet update `active`, `speaking`, `lastInteraction`, `top`, or `bottom` in `state`.
- RGB state reflects the last accepted color command.

## Tests

Run from `AI/`:

```powershell
python -m unittest    # Unit tests without a connected board
python smoke.py       # Local Ollama and MCP integration checks
```
