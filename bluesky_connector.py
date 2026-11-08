"""
Communication with the BlueSky simulator:
  - ZMQ REQ/REP: aircraft state queries (state_reader plugin, port 5555)
  - TCP socket:  sending stack commands (command_receiver plugin, port 10011)
"""
import json
import socket
import zmq

class BlueSkyConnector:
    """Connection to the BlueSky simulator over ZMQ and a TCP socket."""

    def __init__(self, zmq_host: str = "tcp://localhost:5555",
                 tcp_host: str = "localhost", tcp_port: int = 10011,
                 zmq_timeout_ms: int = 3000):
        self.zmq_host = zmq_host
        self.tcp_host = tcp_host
        self.tcp_port = tcp_port
        self.zmq_timeout_ms = zmq_timeout_ms
        self.verbose = True

    # ZMQ
    def _zmq_request(self, message: str) -> dict | None:
        context = zmq.Context()
        sock = context.socket(zmq.REQ)
        sock.setsockopt(zmq.RCVTIMEO, self.zmq_timeout_ms)
        sock.setsockopt(zmq.LINGER, 0)
        sock.connect(self.zmq_host)
        try:
            sock.send_string(message)
            return json.loads(sock.recv_string())
        except zmq.Again:
            if self.verbose:
                print("[BlueSky ZMQ] Timeout - is the state_reader plugin running?")
            return None
        finally:
            sock.close()
            context.term()

    def get_aircraft_state(self, callsign: str) -> dict | None:
        """
        State of one aircraft from the state_reader plugin (the live simulation, not the ADS-B API):
        position, level, heading, speeds (CAS/GS/TAS/Mach), vertical speed, type, the cleared
        targets (sel_alt_ft, sel_hdg, sel_spd_kts or sel_mach) and the conflict flag.
        The full field list: bluesky/plugins/state_reader.py, _state().
        Returns None if the aircraft is not found or the simulator does not answer.
        """
        data = self._zmq_request(callsign.upper().strip())
        if data is None:
            return None
        if "error" in data:
            print(f"[BlueSky ZMQ] {data['error']}")
            return None
        return data

    def list_aircraft(self) -> list[dict] | None:
        """State of all active aircraft (an 'ALL' request). None if the simulator is unreachable."""
        data = self._zmq_request("ALL")
        if data is None:
            return None
        if "error" in data:
            return []
        return data.get("aircraft", [])

    # TCP
    def send_command(self, command: str) -> bool:
        """Send one stack command (command_receiver reads one command per connection)."""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(3)
                s.connect((self.tcp_host, self.tcp_port))
                s.sendall((command + "\n").encode())
            print(f"[BlueSky CMD] Sent: {command}")
            return True
        except (ConnectionRefusedError, socket.timeout, OSError) as e:
            print(f"[BlueSky CMD] Connection failed ({e}) - is the command_receiver plugin running?")
            return False

    @staticmethod
    def build_stack_command(callsign: str, cmd: dict) -> str | None:
        """{"type": "ALT", "value": 37000} -> "ALT WZZ123 37000"."""
        ctype = str(cmd.get("type", cmd.get("command", ""))).upper()
        value = cmd.get("value")
        if ctype in ("ALT", "HDG", "SPD") and value is not None:
            return f"{ctype} {callsign} {int(value)}"
        return None

    # Radar highlight
    def highlight(self, callsign: str, color=(0, 170, 255), default_color=(0, 255, 0),
                  pan: bool = False) -> bool:
        """
        Recolour the aircraft's symbol and label (BlueSky COLOUR command) and the previously
        highlighted aircraft gets its default colour back. 
        pan=True: centre the radar on it.
        """
        callsign = callsign.upper().strip()
        prev = getattr(self, "_highlighted", None)
        if prev and prev != callsign:
            self.send_command(f"COLOUR {prev} {' '.join(map(str, default_color))}")
        ok = self.send_command(f"COLOUR {callsign} {' '.join(map(str, color))}")
        if ok:
            self._highlighted = callsign
            if pan:
                self.send_command(f"PAN {callsign}")
        return ok

    def execute(self, callsign: str, commands: list) -> list[str]:
        """Execute a list of commands; returns the stack commands that were sent successfully."""
        sent = []
        for cmd in commands:
            stack_cmd = self.build_stack_command(callsign, cmd)
            if stack_cmd and self.send_command(stack_cmd):
                sent.append(stack_cmd)
        return sent
