# ATC Voice Chatbot – Virtual Pseudo-Pilot for Air Traffic Control Training

A voice-based virtual pilot for simulator-based air traffic controller (ATC) training. The trainee
controller speaks to the simulated aircraft over a push-to-talk (PTT) radio, exactly as in a real
exercise. The system recognizes the instruction, works out which aircraft is addressed, reads the
instruction back in standard ICAO phraseology with a distinct voice per aircraft, and flies the
aircraft accordingly in the BlueSky traffic simulator.

The project is the demonstrator of the MSc thesis *Virtual Voice Chatbot for Air Traffic Control
Training* (*Légiirányítási képzésben használható virtuális voice chatbot*), Budapest University of
Technology and Economics, Department of Telecommunications and Artificial Intelligence, 2026.
Author: Tamás Sági, supervisor: Dr. Csaba Zainkó.

---

## Contents

1. [Features](#features)
2. [How it works](#how-it-works)
3. [Repository structure](#repository-structure)
4. [Requirements](#requirements)
5. [Installation](#installation)
6. [Groq API key](#groq-api-key)
7. [Running the application](#running-the-application)
8. [Using the user interface](#using-the-user-interface)
9. [Configuration](#configuration)
10. [Tests](#tests)
11. [Updating the data files](#updating-the-data-files)
12. [Troubleshooting](#troubleshooting)
13. [Limitations](#limitations)
14. [Third-party components and licences](#third-party-components-and-licences)

---

## Features

- **Voice control of simulated aircraft** in en-route (area) control: level, heading, speed and
  frequency instructions, combined instructions, radio checks.
- **Callsign recognition** with full and abbreviated callsigns, airline telephony designators
  ("Lufthansa one two charlie") and digit-by-digit numbers. Transmissions addressed to other
  stations are ignored; an ambiguous callsign leads to a request to repeat it.
- **Pilot decisions**: ACCEPT (read back and execute), UNABLE (outside the limits of the aircraft
  type), SAY AGAIN (unclear instruction), ACKNOWLEDGE (no instruction, e.g. a radio check).
- **Rule-based safety layer**: every command proposed by the language model is checked against the
  performance limits of the aircraft type (from the OpenAP model) before it reaches the simulator.
- **Readback check**: missing mandatory readback elements are completed from phraseology templates.
- **Distinct voices**: every aircraft and every controller station gets its own Piper voice.
- **Pilot-initiated calls**: check-in on a new frequency, reports, requests.
- **Deliberate pilot errors** set by the instructor: wrong value, missing reply, incomplete readback.
- **Pseudo-controller**: a virtual controller for the neighbouring sectors, so the exercise can run
  with virtual pilots *and* virtual controllers without any human (closed loop).
- **Live traffic**: each exercise starts from the real traffic around Budapest (ADS-B data from
  adsb.lol), with the three Budapest ACC sectors and one neighbouring unit per adjacent country.
- **Optional radio channel effect** (band-pass filter and noise) on the trainee's voice.
- **Logging** of every exchange with the processing times of each step.

---

## How it works

### Processing a transmission

```
Trainee speaks (PTT held)
   │  16 kHz mono WAV
   ▼
Speech recognition ─── Whisper large-v3-turbo (Groq API), prompted with ATC terms and the
   │                   radio names of the airlines currently in the simulation
   ▼ transcript
Callsign resolver ──── which aircraft is addressed? (none → no reply, ambiguous → "say again")
   │
   ▼ transcript + aircraft state (from BlueSky)
Language model ─────── Qwen3.8-27B (Groq API), JSON mode, temperature 0.1
   │                   → decision + readback + commands
   ▼
Rule-based checks ──── aircraft type limits, valid parameters, complete readback
   │
   ├──► BlueSky ────── ALT / HDG / SPD commands are executed in the simulator
   │
   ▼ readback text
Speech synthesis ───── Piper (local), voice of the aircraft, phraseology normalization ("niner")
   │
   ▼
Reply played back when the frequency is free
```

Typical end-to-end latency (end of the transmission → start of the spoken reply) measured in the
thesis: 1.3 s on average, 2.3 s at most.

### Processes

`start_app.bat` (or `python launcher.py`) starts five cooperating processes:

| Process | File | Role |
|---|---|---|
| BlueSky simulator | `bluesky/BlueSky.py` + plugins `state_reader`, `command_receiver` | traffic simulation and radar display |
| Radio bus | `radio/bus.py` | the "frequency": a ZeroMQ XSUB/XPUB broker that forwards every transmission to the stations listening on it |
| Pilot engine | `engines/pilot.py` | the LLM pilots of all aircraft |
| Controller engine | `engines/controller.py` | the pseudo-controllers of the neighbouring sectors |
| User interface | `ui/app.py` | Dash web application (PTT recording, speech recognition, speech synthesis, pages) |

Ports used on `localhost`:

| Port | Protocol | Used by |
|---|---|---|
| 5555 | ZeroMQ REQ/REP | `state_reader` plugin – aircraft state queries |
| 10011 | TCP | `command_receiver` plugin – commands to BlueSky |
| 5570 / 5571 | ZeroMQ XSUB / XPUB | radio bus (publish / subscribe) |
| 8050 | HTTP | web user interface – http://127.0.0.1:8050 |

### Start-up sequence (`launcher.py`)

1. Generates `bluesky/scenario/budapest_live.scn` from live traffic (up to 50 aircraft within 100 NM
   of Budapest, above 1,000 ft and faster than 150 kt, plus the fixed demo aircraft `DLH12C`).
   Without internet the previous scenario file is reused.
2. Starts BlueSky with the scenario in a new window; the scenario loads the two plugins.
3. Waits until both plugins respond.
4. Starts the radio bus and the two engines in the background (logs in `logs/`).
5. Starts the web UI and opens it in the browser.
6. On exit (the stop button in the UI or Ctrl+C) stops the engines and BlueSky.

---

## Repository structure

```
atc-voice-chatbot/
├── start_app.bat              one-click start on Windows (uses the env\ Python environment)
├── launcher.py                starts and stops all processes
├── config.py                  all settings (models, ports, voices, limits, demo aircraft)
├── main.py                    the processing chain used by the UI (STT → pilot → TTS → BlueSky)
├── requirements.txt           Python dependencies
│
├── engines/
│   ├── pilot.py               LLM pilots of all aircraft
│   └── controller.py          pseudo-controllers
├── radio/
│   ├── bus.py                 frequency server (ZeroMQ broker)
│   ├── client.py              bus client used by the stations
│   └── protocol.py            message format
├── ui/
│   ├── app.py                 Dash application
│   ├── pages/                 traffic, ptt_pilot, ptt_controller, ai_traffic, instructor
│   ├── components.py, controls.py, state.py
│   └── assets/                app.js (push-to-talk key handling), style.css
│
├── stt_engine.py              speech recognition (Groq Whisper) and recorder
├── tts_engine.py              speech synthesis (Piper)
├── voices.py                  voice assignment per aircraft / station
├── radio_channel.py           optional radio effect (band-pass + noise)
├── llm_engine.py              Groq chat client
├── llm_roles.py               pilot and controller logic around the language model
├── pilot_prompts.py           pilot prompt and examples
├── controller_prompts.py      controller prompt and examples
├── callsign_resolver.py       callsign recognition
├── phraseology.py             phraseology normalization, airline telephony designators
├── aircraft_limits.py         performance limits per aircraft type
├── intentional_errors.py      deliberate pilot errors
├── sectors.py, geo.py         sector geometry
├── bluesky_connector.py       client of the two BlueSky plugins
├── generate_live_scenario.py  scenario from live ADS-B traffic (adsb.lol)
├── update_sectors.py          rebuilds data/sectors.json (VATGlasses)
├── update_airlines.py         rebuilds data/airlines.csv (OpenFlights)
│
├── data/
│   ├── sectors.json           Budapest ACC sectors and neighbouring units
│   ├── airlines.csv           ICAO airline codes and telephony designators
│   └── aircraft_limits_openap.csv   type limits generated from OpenAP
├── tools/
│   ├── download_voices.py     downloads the Piper voices used in config.py
│   ├── check_voices.py        listen to the Piper voices (--pilots, --all)
│   └── build_aircraft_limits.py     regenerates the type limits (needs openap)
├── tests/
│   ├── functional_test.py     automated functional test of the pilot logic
│   └── functional_cases.csv   the 27 test cases with their expected results
├── test_instructions.txt      example instructions for trying the system by voice
│
└── bluesky/                   git submodule: BlueSky fork with the two plugins
    └── plugins/state_reader.py, plugins/command_receiver.py
```

Folders created at runtime and not stored in the repository: `env/` (Python environment),
`piper_models/` (voices), `logs/`, `stt_input/`, `tts_output/`, `results/`.

---

## Requirements

| | |
|---|---|
| Operating system | Windows 10/11 (developed and tested on Windows 11). The code is mostly portable, but `start_app.bat` and opening BlueSky in a new console are Windows-specific. |
| Python | **3.10** (tested with 3.10.22, conda environment) |
| Hardware | any recent laptop; tested on AMD Ryzen 7, 16 GB RAM. No GPU needed: speech recognition and the language model run in the cloud, Piper runs on the CPU. |
| Audio | microphone (a headset is recommended) and speakers/headphones |
| Network | internet access for the Groq API and the live traffic download |
| Account | a free Groq API key (see below) |
| Disk | about 1.5 GB (Python environment ≈ 1 GB, Piper voices ≈ 0.5 GB) |

---

## Installation

### 1. Clone the repository with the BlueSky submodule

```bat
git clone --recurse-submodules https://github.com/sagitamas/atc-voice-chatbot.git
cd atc-voice-chatbot
```

If you already cloned it without the submodule:

```bat
git submodule update --init --recursive
```

The `bluesky` folder must contain `BlueSky.py` and `plugins\state_reader.py`.
The submodule points to the `atc-voice-chatbot` branch of https://github.com/sagitamas/bluesky.

### 2. Create the Python environment in the `env` folder

`start_app.bat` expects the environment in `env\` inside the project folder. With conda
(Miniconda or Anaconda):

```bat
conda create -p .\env python=3.10 -y
conda activate .\env
pip install -r requirements.txt
```

Alternatively, any Python 3.10 environment works if you start the application with
`python launcher.py` instead of `start_app.bat`:

```bat
py -3.10 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Download the Piper voices

```bat
python tools\download_voices.py
```

This downloads every voice referenced in `config.TTS_VOICES` into `piper_models\` (only the
missing ones). `python tools\download_voices.py --check` lists what is present and what is missing.

### 4. Set the Groq API key

See the next section.

---

## Groq API key

Speech recognition (Whisper) and the language model (Qwen3.8-27B) are called through the
[Groq](https://groq.com) API, so a key is required.

1. Sign up at https://console.groq.com and create a key under **API Keys**. The free tier is
   enough for trying the system; its rate limits can slow down longer test runs.
2. Provide the key in **one** of two ways:
   - **Environment variable** (preferred):
     ```bat
     setx GROQ_API_KEY "gsk_your_key_here"
     ```
     (open a new terminal afterwards), or
   - **Key file**: create `groq_key.txt` in the project folder with the key on its first line.

`config.py` reads the environment variable first, then the file. `groq_key.txt` is listed in
`.gitignore` – **never commit your key**.

To change the models, edit `LLM_MODEL` and `STT_MODELS` in `config.py`. Both services use
interfaces that a locally hosted model could also provide, so an on-premise deployment is a
configuration change.

---

## Running the application

```bat
start_app.bat
```

or, from an activated environment:

```bat
python launcher.py
```

The console shows the five start-up steps. BlueSky opens in its own window with the radar display,
and the web UI opens in the browser at http://127.0.0.1:8050. Stop everything with the stop button
in the top bar of the UI (or Ctrl+C in the launcher console).

Logs:
- `logs/interactions.jsonl` – every exchange (transcript, recognized aircraft, decision, readback,
  commands, processing times)
- `logs/bus.log`, `logs/pilot_engine.log`, `logs/controller_engine.log` – output of the radio bus and the engines

---

## Using the user interface

The top bar of every page shows whether BlueSky and the engines are running.

| Page | Purpose |
|---|---|
| **Traffic** | lists the aircraft; selecting one highlights it on the BlueSky radar and shows its current and cleared values and type limits. The instructor can set level, heading and speed directly. |
| **Push-to-talk to pilot** | the main page: you are the controller. Hold **Space** (or the PTT button) while speaking, release to send. Shows the transcript, the recognized aircraft, the readback and decision, the commands sent to BlueSky and the processing times; the reply is played in the aircraft's voice. |
| **Push-to-talk to controller** | the mirror page: you fly an aircraft and talk to the pseudo-controller; clearances can be executed automatically. |
| **Traffic simulation** | starts the closed loop of virtual pilots and pseudo-controllers, changes the simulation speed, lets you listen to the radio traffic. |
| **Instructor** | sets deliberate pilot errors (for the next transmission or with a probability) and lists the injected errors. Open it in a separate window – the trainee's page never shows that an error was deliberate. |

Example: the demo aircraft **DLH12C** ("Lufthansa one two charlie", A320) starts at FL340 west of
Budapest, heading east:

> "Lufthansa one two charlie, climb flight level three six zero."
> → "Climb flight level three six zero, Lufthansa one two charlie." (and the aircraft climbs)

More examples are in `test_instructions.txt`.

---

## Configuration

All settings are in `config.py`. The most important ones:

| Setting | Meaning |
|---|---|
| `LLM_MODEL`, `CONTROLLER_LLM_MODEL` | Groq model of the pilots and of the pseudo-controllers |
| `STT_MODELS`, `STT_DEFAULT_MODEL` | Whisper models selectable in the UI (default: `whisper-large-v3-turbo`) |
| `TTS_VOICES`, `TTS_PILOT_VOICES`, `TTS_PILOT_VOICE_OVERRIDES` | voices of the stations and the pool of pilot voices |
| `RADIO_ENABLED`, `RADIO_BAND_HZ`, `RADIO_SNR_DB` | radio channel effect on the trainee's voice |
| `MAX_LEVEL_FT`, `MIN_SPEED_KT`, `MAX_SPEED_KT` | default limits for aircraft types without data |
| `DEMO_AIRCRAFT` | aircraft always added to the live scenario (empty list = live traffic only) |
| `PRACTICE_FREQUENCY` | frequency used by the push-to-talk pages |
| `HANDOVER_LEAD_S`, `CHECKIN_WINDOW_S` | timing of handovers in the closed loop |
| ports (`ZMQ_HOST`, `BS_PORT`, `BUS_*_PORT`) | change only if a port is already in use |

The radio bus address and the handover lead time can also be set with the environment variables
`ATC_BUS_HOST`, `ATC_BUS_PUB_PORT`, `ATC_BUS_SUB_PORT` and `ATC_HANDOVER_LEAD_S`.

---

## Tests

### Automated functional test

Tests the pilot logic with **written** instructions (no speech recognition or synthesis), using the
same code as the pilot engine. Every case of `tests/functional_cases.csv` is run several times;
before each run the demo aircraft is reset to its starting state.

Requirements: BlueSky running with the two plugins (start the application with `start_app.bat`
first) and the Groq API key. The pilot engine and the UI do not have to run.

```bat
python tests\functional_test.py                  :: every case, 3 repeats
python tests\functional_test.py --repeats 5
python tests\functional_test.py --cases 2,4,24   :: selected cases only
python tests\functional_test.py --no-reset       :: keep the state between cases
```

Each run checks the decision, the commands sent to the simulator and the readback (required and
forbidden elements). Results: `results/functional_<date>_<time>.csv` and a summary on the console.

The 27 test cases cover level, heading, speed and frequency instructions, combined instructions,
radio checks, refusals (UNABLE / SAY AGAIN), callsign handling and deliberate pilot errors. In the thesis, 78 of 81 runs (96%) passed.

### Spoken test

The same cases spoken on the *Push-to-talk to pilot* page; the processing times of every step are
logged in `logs/interactions.jsonl`.

---

## Updating the data files

| Command | Updates |
|---|---|
| `python update_sectors.py` | `data/sectors.json` from the VATGlasses dataset |
| `python update_airlines.py` | `data/airlines.csv` from the OpenFlights airline database |
| `python tools\build_aircraft_limits.py` | `data/aircraft_limits_openap.csv` (needs `pip install openap`) |
| `python generate_live_scenario.py` | the live scenario only (normally done by the launcher) |

---

## Troubleshooting

| Problem | Solution |
|---|---|
| `Python environment not found: ...\env` | create the environment in `env\` (Installation step 2) or run `python launcher.py` from your own environment |
| The UI says BlueSky is not running | check the BlueSky window for errors; check that the `bluesky` submodule is complete and that ports 5555 and 10011 are free |
| No reply, Groq authentication error | the API key is missing or wrong (`GROQ_API_KEY` or `groq_key.txt`) |
| Replies take ~10 s | Groq free-tier rate limit; wait a minute or use a paid key |
| No sound | check the default output device in Windows, or set `AUDIO_OUTPUT_DEVICE` in `config.py`; run `python tools\check_voices.py --pilots` |
| Missing voice / Piper error | run `python tools\download_voices.py` |
| The recording is ignored | speak longer than 0.3 s and closer to the microphone (`STT_MIN_LEVEL`, `STT_MIN_DURATION_S`) |
| No live traffic | without internet the previous scenario is used; the demo aircraft is always added |

---

## Limitations

- En-route control only; approach and tower instructions (approach clearances, runway and taxi
  instructions) are not implemented.
- Speech recognition and the language model run in the cloud (Groq). In a real training center the
  trainees' voice should be processed on-premise; the components use interfaces that allow this.
- The callsign is the weakest point of the speech chain: a misrecognized callsign leads to no reply
  or a request to repeat, never to a wrong aircraft acting.
- Single-user installation: all pages share one server session.

---

## Third-party components and licences

- **BlueSky** – open-source ATC simulator, TU Delft (GPL-3.0). Used as a submodule (fork with two
  added plugins).
- **Piper** – local neural text-to-speech, Open Home Foundation (GPL-3.0); voices from
  `rhasspy/piper-voices` on Hugging Face, each with its own licence.
- **Whisper** (OpenAI) and **Qwen3.8-27B**, accessed through the Groq API under Groq's terms.
- **OpenAP** – aircraft performance model (TU Delft) used to generate the type limits.
- **adsb.lol** – live ADS-B traffic, **VATGlasses** – sector data, **OpenFlights** – airline data.
