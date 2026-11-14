"""
RadioClient: one station on the radio bus. Thread-safe: any thread can transmit
a background thread listens and
    - collects the transmissions heard (history),
    - remembers the latest heartbeat of every station (stations),
    - wakes up whoever waits for an answer (request()),
    - and hands every message to the registered handlers / the inbox (engines).
"""

import queue
import socket
import threading
import time
from collections import deque

import zmq

import config
from radio.protocol import SYS_TOPIC, decode, encode, freq_topic, new_message

CONNECT_SETTLE_S = 0.5
HISTORY = 500


class RadioClient:
    def __init__(self, role: str, station: str, frequencies: list[str] | None = None,
                 listen_all: bool = False, host: str | None = None, use_inbox: bool = False):
        """
        role: kind of station(pilot_engine, controller_engine, ui)
        station: unique name of this station
        frequencies: the frequencies this station listens to
        listen_all: listen to every frequency instead
        host: the machine running the bus (default: config.BUS_HOST -> localhost).
        use_inbox: put every message into a queue
        """
        self._use_inbox = use_inbox
        self.role, self.station = role, station
        host = host or config.BUS_HOST
        ctx = zmq.Context.instance()
        self._pub = ctx.socket(zmq.PUB)
        self._pub.setsockopt(zmq.LINGER, 0)
        self._pub.connect(f"tcp://{host}:{config.BUS_PUB_PORT}")
        self._sub = ctx.socket(zmq.SUB)
        self._sub.setsockopt(zmq.LINGER, 0)
        self._sub.connect(f"tcp://{host}:{config.BUS_SUB_PORT}")
        self._sub.setsockopt_string(zmq.SUBSCRIBE, SYS_TOPIC)
        topics = [freq_topic(None)] if listen_all else [freq_topic(f) for f in frequencies or []]
        for t in topics:
            self._sub.setsockopt_string(zmq.SUBSCRIBE, t)
        self._pub_lock = threading.Lock()
        self._connected_at = time.time()
        self._waiters: dict[str, tuple[threading.Event, list]] = {}
        self._waiters_lock = threading.Lock()
        self._handlers = []
        self.inbox: queue.Queue = queue.Queue()
        self.history: deque = deque(maxlen=HISTORY)
        self.stations: dict[str, dict] = {}
        self._stop = threading.Event()
        threading.Thread(target=self._listen, daemon=True, name=f"radio-{station}").start()

    # Sending 
    def publish(self, msg: dict) -> dict:
        wait = CONNECT_SETTLE_S - (time.time() - self._connected_at)
        if wait > 0:
            time.sleep(wait)
        with self._pub_lock:
            self._pub.send_multipart(encode(msg))
        return msg

    def transmit(self, freq: str, text: str, to: str | None = None, in_reply_to: str | None = None,
                 data: dict | None = None, role: str | None = None, station: str | None = None) -> dict:
        """Speaks on a frequency"""
        return self.publish(new_message("transmission", role or self.role, station or self.station,
                                        freq=freq, text=text, to=to, in_reply_to=in_reply_to, data=data))

    def request(self, msg: dict, timeout: float | None = None) -> dict | None:
        """Publishes msg and waits for the first message answering it (in_reply_to)"""
        event, box = threading.Event(), []
        with self._waiters_lock:
            self._waiters[msg["id"]] = (event, box)
        try:
            self.publish(msg)
            event.wait(timeout if timeout is not None else config.ENGINE_TIMEOUT_S)
            return box[0] if box else None
        finally:
            with self._waiters_lock:
                self._waiters.pop(msg["id"], None)

    def on_message(self, handler):
        """handler(msg) is called (in the listener thread) for every non-status message."""
        self._handlers.append(handler)

    def online(self, role: str, max_age_s: float = 6.0) -> list[dict]:
        """Status messages of the stations with this role heard in the last max_age_s seconds."""
        now = time.time()
        return [s["msg"] for s in self.stations.values()
                if s["msg"]["from"]["role"] == role and now - s["t"] <= max_age_s]

    def wait_for(self, role: str, timeout: float = 3.0, match=None) -> bool:
        """
        True as soon as a station with this role is online
        """
        end = time.time() + timeout
        while True:
            if any(match is None or match(m) for m in self.online(role)):
                return True
            if time.time() >= end:
                return False
            time.sleep(0.1)

    def start_heartbeat(self, data_fn=None, interval_s: float = 2.0):
        """Publishes a status message every interval_s seconds"""
        def beat():
            while not self._stop.is_set():
                try:
                    self.publish(new_message("status", self.role, self.station,
                                             data={"host": socket.gethostname(), **(data_fn() if data_fn else {})}))
                except zmq.ZMQError:
                    pass
                self._stop.wait(interval_s)
        threading.Thread(target=beat, daemon=True, name=f"heartbeat-{self.station}").start()

    def _listen(self):
        poller = zmq.Poller()
        poller.register(self._sub, zmq.POLLIN)
        while not self._stop.is_set():
            if not dict(poller.poll(100)):
                continue
            msg = decode(self._sub.recv_multipart())
            if msg is not None:
                self._dispatch(msg)

    def _dispatch(self, msg: dict):
        if msg["type"] == "status":
            self.stations[msg["from"]["station"]] = {"msg": msg, "t": time.time()}
            return
        self.history.append(msg)
        with self._waiters_lock:
            waiter = self._waiters.get(msg.get("in_reply_to"))
        if waiter and not waiter[1]:
            waiter[1].append(msg)
            waiter[0].set()
        if self._use_inbox:
            self.inbox.put(msg)
        for h in self._handlers:
            try:
                h(msg)
            except Exception as e:
                print(f"[RadioClient] handler error: {e}")
