"""A connection to one other device, and what goes over it.

One JSON object per message (SPEC.md part 4.3):

    {"v": 1, "op": "hello",    "device", "name", "kind", "room", "offers", "borrowing"}
    {"v": 1, "op": "request",  "id", "message": {"type", "data", "context"}, "timeout_ms"}
    {"v": 1, "op": "response", "id", "message": {...}}
    {"v": 1, "op": "event",    "message": {...}}
    {"v": 1, "op": "error",    "id", "code"}

A Link is the same whatever carries it (WebRTC between two devices, or a
loopback in tests): ``send`` may be called from any thread, and what arrives
is handed to ``on_frame(link, frame)``.
"""
import json
import threading

from ovos_bus_client.message import Message

V = 1


def pack(message: Message) -> dict:
    return {"type": message.msg_type, "data": message.data or {}, "context": message.context or {}}


def unpack(d: dict) -> Message:
    return Message(str(d.get("type", "")), dict(d.get("data") or {}), dict(d.get("context") or {}))


def encode(op: str, **fields) -> str:
    return json.dumps(dict(fields, v=V, op=op), separators=(",", ":"))


def decode(raw) -> dict:
    try:
        frame = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(frame, dict) or frame.get("v") != V or not isinstance(frame.get("op"), str):
        return None
    return frame


class Link:
    """One open connection to one device."""

    def __init__(self, device: str):
        self.device = device
        self._on_frame = None      # (link, frame dict)
        self._early = []           # frames that came before anyone listened
        self.on_close = None       # (link)
        self.closed = False

    @property
    def on_frame(self):
        return self._on_frame

    @on_frame.setter
    def on_frame(self, handler):
        self._on_frame = handler
        early, self._early = self._early, []
        for frame in early:
            if handler:
                handler(self, frame)

    def send(self, op: str, **fields) -> bool:
        """Send a frame; False if the link is gone."""
        if self.closed:
            return False
        try:
            self._send(encode(op, **fields))
            return True
        except Exception:
            self.close()
            return False

    def _send(self, text: str):
        raise NotImplementedError

    def received(self, text):
        frame = decode(text)
        if frame is None:
            return
        if self._on_frame:
            self._on_frame(self, frame)
        else:
            self._early.append(frame)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self._close()
        if self.on_close:
            self.on_close(self)

    def _close(self):
        pass


class _Loop(Link):
    def __init__(self, device):
        super().__init__(device)
        self.other = None
        self.lock = threading.Lock()

    def _send(self, text):
        self.other.received(text)

    def _close(self):
        if not self.other.closed:
            self.other.close()


def loopback(a: str, b: str) -> tuple:
    """Two ends of one link in the same process: (a's link to b, b's link to a)."""
    to_b, to_a = _Loop(b), _Loop(a)
    to_b.other, to_a.other = to_a, to_b
    return to_b, to_a
