"""How devices in a group find each other and set up a connection, with no
server: through the group's storage (the same kinds as ovos-PHAL-plugin-sync's
- a private GitHub repository, WebDAV, a folder).

Every device writes one sealed file there and reads the others':

    {"device", "name", "kind", "room", "offers", "seen",
     "signals": {other device: {"offer"|"answer": sdp, "n": nonce, "t"}}}

The device with the lower id makes the WebRTC offer, the other answers, and
the first makes the connection with the answer. The offers and answers carry
each side's DTLS fingerprint, and only a device with the group's secret can
read or write them - so only the group can connect.

The files are sealed with a key made from the group's secret but not equal
to it, in a folder of their own, so peers' files and sync's never mix.
"""
import base64
import hashlib
import hmac
import json
import time
import uuid

from ovos_utils.log import LOG
from ovos_phal_plugin_sync import crypto
from ovos_phal_plugin_sync.backends import BackendError, make as make_backend

NAME = "ovos-PHAL-plugin-peers"
#: an offer nobody answered is made again after this (s)
STALE = 45
#: a link the other device's file, written this long after it came up (s),
#: doesn't list is gone there (its page was reloaded): it is made again
GONE_THERE = 10


def peers_secret(secret: str) -> str:
    """peers' own key, made from the group's secret."""
    raw = base64.urlsafe_b64decode(secret + "=" * (-len(secret) % 4))
    derived = hmac.new(raw, b"ovos-peers\x01", hashlib.sha256).digest()
    return base64.urlsafe_b64encode(derived).decode().rstrip("=")


class Rendezvous:
    def __init__(self, group, secret, storage, exchange, connector=None, online=120, claim=None):
        """
        group     "mine" or "house"
        connector makes the connections (None: know the others, connect to none)
        online    a device whose file is older than this is offline (s)
        claim     (device, group) -> True if this group may connect to it now
                  (a device can be in both groups; only one connects)
        """
        self.group = group
        self.secret = peers_secret(secret)
        self.storage = storage
        self.exchange = exchange
        self.connector = connector
        self.online = online
        self.claim = claim or (lambda device, group: True)
        self.backend = make_backend(storage, crypto.group_id(self.secret))
        self.signals = {}
        self.since = {}                # device -> when its link was first seen here
        self.seen = {}        # file name -> (tag, data)
        self.problem = ""

    @property
    def me(self):
        return self.exchange.device

    def _own(self) -> dict:
        ex = self.exchange
        from ovos_phal_plugin_peers import offers as O
        return {"device": ex.device, "name": ex.name, "kind": ex.kind, "room": ex.room, "seen": time.time(),
                "offers": O.shared(ex.offers.values()), "signals": self.signals,
                # the devices this one is connected to: a device that still
                # thinks it is connected here, and isn't, sees it (_connect)
                "linked": sorted(ex.links)}

    def tick(self) -> bool:
        """Look once. True while a connection is being set up (look again soon)."""
        try:
            self._write()
            others = {}
            for name, tag in self.backend.list().items():
                if not name.endswith(".sealed") or name == f"{self.me}.sealed":
                    continue
                if self.seen.get(name, (None,))[0] != tag:
                    try:
                        data = json.loads(crypto.unseal(self.secret, self.backend.read(name)))
                    except (crypto.SealError, ValueError):
                        LOG.warning(f"{NAME}: {name} in the {self.group} group isn't sealed by the group")
                        continue
                    self.seen[name] = (tag, data)
                others[name] = self.seen[name][1]
            self.problem = ""
        except BackendError as e:
            self.problem = str(e)[:300]
            LOG.info(f"{NAME}: the {self.group} group's storage could not be reached: {e}")
            return False
        busy = False
        before = json.dumps(self.signals, sort_keys=True)
        for data in others.values():
            device = str(data.get("device") or "")
            if not device or device == self.me:
                continue
            self.exchange.learn(device, data.get("name"), data.get("kind"), data.get("offers") or [], self.group,
                                room=data.get("room") or "")
            if self._connect(device, data):
                busy = True
        if json.dumps(self.signals, sort_keys=True) != before:
            try:
                self._write()                  # an offer or answer goes out now, not next look
            except BackendError as e:
                self.problem = str(e)[:300]
        return busy

    def _write(self):
        self.backend.write(f"{self.me}.sealed", crypto.seal(self.secret, json.dumps(self._own()).encode()))

    def _connect(self, device, data) -> bool:
        if device in self.exchange.links:
            since = self.since.setdefault(device, time.time())
            theirs = data.get("linked")
            if isinstance(theirs, list) and self.me not in theirs \
                    and float(data.get("seen") or 0) > since + GONE_THERE:
                # They aren't connected to this device any more (an Emkay
                # whose page was reloaded), but the link here never heard it
                # end: without this, nobody would ever connect again.
                LOG.info(f"{NAME}: {data.get('name') or device} isn't connected here any more: connecting again")
                self.since.pop(device, None)
                self.signals.pop(device, None)            # a new offer or answer, now
                link = self.exchange.links.get(device)
                if link is not None:
                    link.close()
                    if self.exchange.links.get(device) is link:
                        self.exchange._closed(link)
                return True
            if self.signals.pop(device, None) is not None:
                LOG.info(f"{NAME}: connected to {data.get('name') or device}")
            return False
        self.since.pop(device, None)
        if not self.connector or time.time() - float(data.get("seen") or 0) > self.online:
            self.signals.pop(device, None)
            return False
        if not self.claim(device, self.group):
            return False
        theirs = (data.get("signals") or {}).get(self.me) or {}
        mine = self.signals.get(device) or {}
        try:
            # A connector may return None from offer() or answer() while it is
            # still working (in a browser, WebRTC answers later): it is then
            # asked again at the next look, and must give the same one.
            if self.me < device:
                if not mine or (not mine.get("done") and time.time() - mine.get("t", 0) > STALE):
                    sdp = self.connector.offer(device)
                    if sdp:
                        self.signals[device] = {"offer": sdp, "n": uuid.uuid4().hex[:12], "t": time.time()}
                elif theirs.get("answer") and theirs.get("n") == mine.get("n") and not mine.get("done"):
                    self.connector.accept(device, theirs["answer"])
                    mine["done"] = True
                elif mine.get("done") and time.time() - mine.get("t", 0) > STALE:
                    self.signals.pop(device, None)            # answered but never opened: start over
            elif theirs.get("offer") and theirs.get("n") != mine.get("n"):
                sdp = self.connector.answer(device, theirs["offer"])
                if sdp:
                    self.signals[device] = {"answer": sdp, "n": theirs["n"], "t": time.time()}
        except Exception as e:
            LOG.warning(f"{NAME}: connecting to {data.get('name') or device}: {e}")
            self.signals.pop(device, None)
        return True

    def leave(self):
        """Take this device's file out of the group's storage view (best effort:
        an empty, sealed file nobody will connect to)."""
        try:
            gone = {"device": self.me, "name": self.exchange.name, "kind": self.exchange.kind,
                    "seen": 0, "offers": [], "signals": {}}
            self.backend.write(f"{self.me}.sealed", crypto.seal(self.secret, json.dumps(gone).encode()))
        except BackendError:
            pass
