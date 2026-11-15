"""
Starts everything in one step:

1. Generates the budapest_live.scn scenario from live traffic (falls back to the previous file if there is no internet)
2. Starts BlueSky with the scenario in a separate window (the plugins are loaded from the .scn file)
3. Waits until state_reader and command_receiver respond
4. Starts the radio bus and the engines in the background (logs in logs/): radio.bus, engines.pilot, engines.controller
5. Starts the web UI (ui/app.py, opens in the browser)
6. On exit (the Quit button or Ctrl+C) stops the engines and BlueSky
"""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import config
import generate_live_scenario as scen
from bluesky_connector import BlueSkyConnector

ROOT = Path(__file__).resolve().parent
BLUESKY_DIR = Path(config.BLUESKY_DIR)
BLUESKY_SCRIPT = config.BLUESKY_SCRIPT
SCN_PATH = Path(scen.OUTPUT_DIR) / scen.OUTPUT_FILE
STARTUP_TIMEOUT_S = 180


def step(msg):
    print(f"\n=== {msg} ===")


def generate_scenario() -> bool:
    step("1/5--Generating the scenario")
    try:
        if scen.main():
            return True
    except Exception as e:
        print(f"[!] Generation error: {e}")
    if SCN_PATH.exists():
        print(f"Using the existing scenario: {SCN_PATH}")
        return True
    print(f"[!] No scenario file: {SCN_PATH}")
    return False

def sim_running(bs: BlueSkyConnector) -> bool:
    return bs.list_aircraft() is not None


def tcp_open(host, port) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def start_bluesky() -> subprocess.Popen:
    step("2/5--Starting BlueSky")
    cmd = [sys.executable, BLUESKY_SCRIPT, "--scenfile", SCN_PATH.name]
    print(f"{' '.join(cmd)}   (folder: {BLUESKY_DIR})")
    flags = subprocess.CREATE_NEW_CONSOLE if sys.platform == "win32" else 0
    return subprocess.Popen(cmd, cwd=BLUESKY_DIR, creationflags=flags)


def wait_for_sim(bs: BlueSkyConnector, proc: subprocess.Popen | None) -> bool:
    step("3/5--Waiting for the simulator")
    t0 = time.time()
    t_empty = None
    op_sent = False
    while time.time() - t0 < STARTUP_TIMEOUT_S:
        if proc is not None and proc.poll() is not None:
            print(f"[!] BlueSky exited (code: {proc.returncode}). Check the BlueSky window.")
            return False
        aircraft = bs.list_aircraft()
        # The simulator answers but has no aircraft yet: if that lasts, start it (OP)
        if aircraft == []:
            t_empty = t_empty or time.time()
            if not op_sent and time.time() - t_empty > 15 and tcp_open(config.BS_HOST, config.BS_PORT):
                bs.send_command("OP")
                op_sent = True
        if aircraft:
            ok_tcp = tcp_open(config.BS_HOST, config.BS_PORT)
            print(f"state_reader: OK ({len(aircraft)} aircraft)   "
                  f"command_receiver: {'OK' if ok_tcp else 'NOT RESPONDING'}")
            if not ok_tcp:
                print("[!] Commands will not reach BlueSky. "
                      "In the BlueSky console: PLUGINS LOAD COMMAND_RECEIVER")
            return True
        print(f"  ... {int(time.time() - t0)} s", end="\r")
        time.sleep(2)
    print(f"[!] The simulator did not start within {STARTUP_TIMEOUT_S} s.")
    return False


def stop_bluesky(proc: subprocess.Popen):
    print("Stopping BlueSky...")
    stop_process(proc)


def stop_process(proc: subprocess.Popen):
    """Stops a process and its children."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        proc.terminate()


ENGINES = [  # name, module, log file
    ("radio bus", "radio.bus", "bus.log"),
    ("pilot engine", "engines.pilot", "pilot_engine.log"),
    ("controller engine", "engines.controller", "controller_engine.log"),
]


def leftover_engines() -> list:
    """Bus / engine processes of this project that are still running, e.g. from an earlier launcher
    whose window was closed (they would keep answering with the old code)."""
    import psutil
    modules = {m for _, m, _ in ENGINES}
    found = []
    for p in psutil.process_iter(["cmdline"]):
        try:
            cmd = p.info["cmdline"] or []
            if "-m" in cmd and cmd[cmd.index("-m") + 1] in modules and Path(p.cwd()).resolve() == ROOT:
                found.append(p)
        except (psutil.Error, ValueError, IndexError):
            continue
    return found


def start_engines() -> list[tuple[str, subprocess.Popen]]:
    """Starts the radio bus and the engines as background processes (output in logs/)."""
    import psutil
    step("4/5--Starting the radio bus and the engines")
    if config.BUS_HOST not in ("localhost", "127.0.0.1"):
        print(f"BUS_HOST is {config.BUS_HOST} - the bus and the engines are expected to run there.")
        return []
    leftovers = leftover_engines()
    for p in leftovers:
        print(f"Stopping a leftover {' '.join(p.info['cmdline'][-2:])} (pid {p.pid}) from an earlier run")
        p.kill()
    psutil.wait_procs(leftovers, timeout=5)
    if tcp_open("localhost", config.BUS_PUB_PORT):
        print(f"[!] Port {config.BUS_PUB_PORT} is used by another program - bus and engines not started.")
        return []
    (ROOT / "logs").mkdir(exist_ok=True)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    procs = []
    for name, module, log in ENGINES:
        with open(ROOT / "logs" / log, "a", encoding="utf-8") as out:
            procs.append((name, subprocess.Popen([sys.executable, "-m", module], cwd=ROOT, env=env,
                                                 stdout=out, stderr=subprocess.STDOUT, creationflags=flags)))
        print(f"{name:18} started   (log: logs/{log})")
    return procs


def stop_engines(procs: list[tuple[str, subprocess.Popen]]):
    for name, proc in procs:
        if proc.poll() is None:
            print(f"Stopping the {name}...")
            stop_process(proc)


def main():
    if not config.GROQ_API_KEY or config.GROQ_API_KEY == config.API_KEY_PLACEHOLDER:
        print("[!] The Groq API key is not set (groq_key.txt or GROQ_API_KEY).")
        return 1

    bs = BlueSkyConnector(config.ZMQ_HOST, config.BS_HOST, config.BS_PORT, zmq_timeout_ms=800)
    bs.verbose = False
    proc = None

    if sim_running(bs):
        step("BlueSky is already running - skipping generation and startup")
    else:
        if not generate_scenario():
            return 1
        proc = start_bluesky()
        if not wait_for_sim(bs, proc):
            if proc.poll() is None:
                stop_bluesky(proc)
            return 1

    engines = start_engines()

    def cleanup():
        stop_engines(engines)
        if proc is not None and proc.poll() is None:
            stop_bluesky(proc)

    step("5/5--Starting the chatbot")
    try:
        from ui.app import run as run_web_ui
        run_web_ui(on_exit=cleanup)
    except KeyboardInterrupt:
        pass
    finally:
        cleanup()
    return 0


if __name__ == "__main__":
    sys.exit(main())
