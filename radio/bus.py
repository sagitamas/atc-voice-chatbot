"""
The frequency server. Every station (pilot engine, controller engine, UI) connects to it:
    - publishes its messages to BUS_PUB_PORT (XSUB socket)
    - listens on BUS_SUB_PORT(XPUB socket)
ZeroMQ forwards each message only to the stations subscribed to its topic.
"""
import json
import sys
import threading
from pathlib import Path

import zmq

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
from radio.protocol import decode  # noqa: E402

LOG_FILE = ROOT / "logs" / "radio.jsonl"
CAPTURE = "inproc://radio-capture"

def _logger(ctx: zmq.Context):
    """Writes every message passing the bus to the console and logs/radio.jsonl."""
    sock = ctx.socket(zmq.PULL)
    sock.connect(CAPTURE)
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG_FILE, "a", encoding="utf-8") as log:
        while True:
            frames = sock.recv_multipart()
            msg = decode(frames)
            if msg is None or msg["type"] == "status":
                continue  # subscription frames and heartbeats are not logged
            log.write(json.dumps(msg, ensure_ascii=False) + "\n")
            log.flush()
            who = f"{msg['from']['role']}:{msg['from']['station']}"
            text = msg.get("text") or f"({msg['type']}: {(msg.get('data') or {}).get('error', '')})"
            print(f"[{msg['ts'][11:19]}] {msg.get('freq')}  {who:32.32} {text}", flush=True)

def run(pub_port: int, sub_port: int):
    ctx = zmq.Context.instance()
    xsub = ctx.socket(zmq.XSUB)
    xsub.bind(f"tcp://*:{pub_port}")
    xpub = ctx.socket(zmq.XPUB)
    xpub.bind(f"tcp://*:{sub_port}")
    capture = ctx.socket(zmq.PUSH)
    capture.bind(CAPTURE)
    threading.Thread(target=_logger, args=(ctx,), daemon=True).start()
    print(f"[Radio bus] publish -> tcp://*:{pub_port}   listen <- tcp://*:{sub_port}   log: {LOG_FILE}", flush=True)
    try:
        zmq.proxy(xsub, xpub, capture)      # forwards forever (subscriptions flow back automatically)
    except (KeyboardInterrupt, zmq.ContextTerminated):
        pass

if __name__ == "__main__":
    run(config.BUS_PUB_PORT, config.BUS_SUB_PORT)
