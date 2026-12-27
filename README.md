# Lumo · Arduino Uno

Lumo is an autonomous desktop AI companion that responds to console messages through an LCD, an RGB LED and a buzzer

It can also initiate interactions on its own

**I wrote all the code in `src/` and AI generated all the code in `AI/`**

## Architecture

- `src/` — C++ firmware for Arduino Uno (ATmega328P, 16 MHz, 2 KB SRAM) using PlatformIO, ArduinoJson 6 and LiquidCrystal_I2C
- `AI/` — Python 3.15, local Ollama running `qwen3:1.7b` and asynchronous device control through MCP and PySerial
- `AI/lumo.db` — local memory, ratings and training logs
- Git excludes the database and `AI/data/`

## Wiring

| Component | Uno pins | Notes |
|---|---|---|
| Button 1 | D2 → GND | Toggles command processing, INPUT_PULLUP |
| Button 2 | D4 → GND | INPUT_PULLUP, no action assigned yet |
| RGB LED | R → D5, G → D6, B → D9 | Common cathode to GND, one 330 Ω resistor per channel |
| Passive buzzer | D8, GND | 100–5000 Hz |
| Analog microphone | AO → A0 | Peak-to-peak ADC reading, 0–1023 |
| LCD 1602 I²C | SDA → A4, SCL → A5 | Address `0x27`, two rows of 16 ASCII characters |

## Setup

Install Python, PlatformIO CLI and Ollama, then connect the Uno via USB and close the serial monitor

Run these commands in PowerShell from the project root

```powershell
pio run -e uno -t upload
python -m pip install -r AI/requirements.txt
ollama pull qwen3:1.7b
python AI/generate_dataset.py
python AI/AI.py
```

- Upload the firmware again after C++ changes
- Generate the dataset once
- For subsequent launches, run only the last command
- If port detection fails, set `$env:ARDUINO_PORT = "COM5"` before launch using your Uno's port

## Controls

| Input at `You:` | Action |
|---|---|
| `quiet` / `unmute` | Enable or disable quiet mode |
| `+` / `-` | Rate the last completed action within 90 seconds |
| `/hear` | Show the microphone level, baseline and peak |
| `/learn full` / `/learn fast` / `/learn quiet` | Start standard, accelerated or silent training |
| `/learn status` / `/learn stop` | Check or stop the training session |
| `/stats` / `/history` | Show category totals or the last five exercises |
| `/live` / `/live off` / `/live auto` | Show, hide or automatically display the live panel |
| `/trials off` / `/trials on` / `/trials sound` | Disable trials, enable color trials or include sounds in normal mode |
| `exit` | Close the application |

## Learning

Lumo evaluates each plan, makes up to three attempts per exercise and saves successful examples for future decisions

User ratings are stored separately and Qwen's model weights stay unchanged

### Training snapshot · 2026-12-27 20:50

| Exercises | First pass | Passed after retries | Failed | Pass rate | Saved examples |
|---|---|---|---|---|---|
| 565 | 177 | 107 | 281 | 50.3% | 62 |

## Serial protocol

- USB serial at 115200 baud, one JSON object per line terminated by LF
- `rgb`, `lcd`, `buzzer` and `stop` return `OK` or `ERR ...`
- `{"device":"state"}` returns a JSON snapshot
- [Message formats](AI/README.md)

## Firmware limitations

- D2 pauses all serial input, including `state` requests, which can cause `ERR No ACK`
- Buffered commands may run when processing resumes, and resetting the Uno re-enables commands
- The microphone samples only during command processing and can miss short sounds
- Lumo cannot recognize speech, locate sound sources or measure decibels
- The firmware does not yet update `active`, `speaking`, `lastInteraction`, `top` or `bottom`
- RGB reflects the last color command

## Tests

Run from `AI/`

- `python -m unittest` — tests without a board
- `python smoke.py` — local Ollama and MCP checks
