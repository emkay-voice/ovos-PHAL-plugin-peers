"""Lending and borrowing on the bus, over links to other devices.

This is all of peers that skills notice, and none of how devices find each
other or connect (that is rendezvous.py and the connectors): give it links,
and it forwards.

Borrowing: for every namespace another device offers and this one doesn't
have itself, the request types are taken off the local bus, sent to the
lender, and the answer put back on the local bus as the reply to the
original message - with the original context, so the skill that asked gets
it as from a local plugin. When the lender can't be reached, peers answers
itself (``peer_unavailable``, ``peer_timeout``, ``not_allowed``).

Lending: a request from a device is put on the local bus with its context
(``site_id`` and all) plus ``context.peers = {"from", "request"}``, and the
first answer carrying that request id goes back - ``<type>.response``, or the
answer type the offer names for it (``answers``). The borrower puts it on its
own bus as that type, whatever the lender called it. The offered
namespace's events go to the devices that borrow it. A message with
``context.peers`` came from a peer and is never sent on again.

Alongside: an offer marked ``alongside`` is borrowed even when this device
has the namespace itself, and then only requests marked
``context.peers_borrow: true`` go to the lender - the device's own manager
asking the house as one of its sources. Everything else stays here. A marked
request for something nobody lends here is answered at once
(``not_borrowed``), so the asker doesn't wait. The lender takes the mark off
before the request is on its bus. The answer to a marked request comes on
``<answer type>.borrowed``, so nothing waiting for the device's own answer
takes the lender's by mistake.

Addressed (SPEC.md 2.4): an offer marked ``addressed`` is not lent by one
device but sent to some: every device that has it both offers and borrows
it. A request for it carries who it is for in ``context.peers_to`` - a
device id, a device's name, a room, ``"all"``, or a list of these. It goes to
each of them, each answers (``context.peers.from`` says who), and peers ends
with ``ovos.peers.sent {"id", "delivered", "unreachable", "refused"}``. A
name matching no device is answered at once with ``not_found``. The sender
may give the id in ``context.peers_send``; every answer carries it in
``context.peers.send``. The receiving device sees who sent it in
``context.peers.from`` and ``context.peers.name``, and decides by itself what
to do - peers only ever delivers the request type of the offer.
"""
import threading
import time
import uuid

from ovos_bus_client.message import Message
from ovos_utils.log import LOG

from ovos_phal_plugin_peers import offers as O
from ovos_phal_plugin_peers.link import pack, unpack

NAME = "ovos-PHAL-plugin-peers"
#: what the network log (ovos-network-log, Guardian) hears
NETWORK_LOG = "ovos.network.request"
TEXT = {"peer_unavailable": "the device that lends this can't be reached",
        "peer_timeout": "the device that lends this didn't answer in time",
        "not_allowed": "this device may not do that there",
        "not_offered": "that isn't offered there",
        "not_borrowed": "nothing here borrows that",
        "not_found": "no device here is called that"}
#: what ends a send to one or more devices
SENT = "ovos.peers.sent"
#: a lender that didn't answer is passed over for this long (s) while
#: another device lends the same - and asked again after it
PASS_OVER = 300
#: what a lender that didn't answer gets: nothing was done there
NO_ANSWER = ("peer_unavailable", "peer_timeout")


def norm(text) -> str:
    """Names and rooms are matched without case and extra spaces."""
    return " ".join(str(text or "").lower().split())


def reply_type(offer, message) -> str:
    """The offer's answer type - with ``.borrowed`` for a request marked for a lender."""
    t = O.answer_type(offer, message.msg_type)
    return t + ".borrowed" if (message.context or {}).get("peers_borrow") is True else t


class Exchange:
    def __init__(self, bus, device, name="", kind="ovos", offers=None, timeout=5.0,
                 borrow=None, allowed=None, has_locally=None, changed=None, room=""):
        """
        room        the room this device stands in (addressed messages may name it)
        offers      {ns: clean offer} this device lends
        borrow      (ns) -> {"enabled"?: bool, "from": device id or None}
                    (no "enabled": borrowed, unless the offer is opt-in)
        allowed     (device, offer) -> groups that device may use here
        has_locally (ns) -> True when something here answers ns (never borrow it)
        changed     () -> called when devices, links or borrowing changed
        """
        self.bus = bus
        self.device, self.name, self.kind = device, name, kind
        self.room = room or ""
        self.timeout = timeout
        self.borrow_cfg = borrow or (lambda ns: {"from": None})
        self.allowed = allowed or (lambda device, offer: set(offer["groups"]))
        self.has_locally = has_locally or (lambda ns: False)
        self.changed = changed or (lambda: None)
        self.lock = threading.RLock()
        self.links = {}            # device -> Link
        self.known = {}            # device -> {"name", "kind", "group", "room", "offers": {ns: offer}}
        self.wants = {}            # device -> set of ns it borrows from this device
        self.borrowed = {}         # ns -> lender device
        self.alongside = set()     # ns borrowed next to this device's own: only marked requests go
        self.pending = {}          # request id -> (message, timer, lender, offer, send id or None)
        self.serving = {}          # request id -> (link, timer, request type, answer type)
        self.sends = {}            # send id -> {"left": request ids, "ready", "delivered", ...}
        self.offers = {}
        self._lend_handlers = []
        self._borrow_types = set()
        self._addressed_types = set()
        self._told = {}            # device -> what its last hello from here said was used there
        self.passed_over = {}      # device -> until when (monotonic): it lent, but didn't answer
        self.set_offers(offers or {})

    # ---- what this device lends -------------------------------------------

    def set_offers(self, offers: dict):
        with self.lock:
            for topic, handler in self._lend_handlers:
                self.bus.remove(topic, handler)
            self._lend_handlers = []
            self.offers = dict(offers)
            for offer in self.offers.values():
                # two requests may share an answer type: listen once
                for a in dict.fromkeys(O.answer_type(offer, t) for t in O.request_types(offer)):
                    self._lend_handlers.append((a, self._lender_response))
                for t in offer["events"]:
                    self._lend_handlers.append((t, self._lender_event))
            for topic, handler in self._lend_handlers:
                self.bus.on(topic, handler)
        self.recompute()
        self.hello_all()

    def _lender_request(self, link, frame):
        msg = unpack(frame.get("message") or {})
        rid = str(frame.get("id") or "")
        ns = O.ns_of(msg.msg_type, self.offers)
        offer = self.offers.get(ns) if ns else None
        group = O.group_of(offer, msg.msg_type) if offer else None
        if not rid:
            return
        if group is None or O.never(msg.msg_type) or offer.get("send_only"):
            link.send("error", id=rid, code="not_offered")
            self.note("in", link.device, msg.msg_type, False)
            return
        if group not in self.allowed(link.device, offer):
            LOG.info(f"{NAME}: {self._who(link.device)} may not {msg.msg_type} here")
            link.send("error", id=rid, code="not_allowed")
            self.note("in", link.device, msg.msg_type, False)
            return
        timeout = min(max(float(frame.get("timeout_ms") or 0) / 1000, 1.0), 120.0) + 1
        timer = threading.Timer(timeout, lambda: self.serving.pop(rid, None))
        timer.daemon = True
        with self.lock:
            self.serving[rid] = (link, timer, msg.msg_type, O.answer_type(offer, msg.msg_type))
        timer.start()
        context = dict(msg.context)
        context.pop("peers_borrow", None)          # here it is an ordinary request
        context.pop("peers_to", None)              # it has arrived: never sent on from here
        context.pop("peers_send", None)
        context.pop("peers_again", None)
        context["peers"] = {"from": link.device, "request": rid, "name": self._who(link.device)}
        LOG.info(f"{NAME}: {msg.msg_type} for {self._who(link.device)}")
        self.bus.emit(Message(msg.msg_type, msg.data, context))

    def _lender_response(self, message):
        rid = ((message.context or {}).get("peers") or {}).get("request")
        if not rid:
            return
        with self.lock:
            entry = self.serving.get(rid)
            # only the answer to this request: another reply with the same
            # context (an answer type shared by two requests) is not it
            if not entry or entry[3] != message.msg_type:
                return
            del self.serving[rid]
        link, timer, asked, _ = entry
        timer.cancel()
        link.send("response", id=rid, message={"type": message.msg_type, "data": message.data or {}})
        self.note("in", link.device, asked, (message.data or {}).get("ok", True) is not False)

    def _lender_event(self, message):
        if (message.context or {}).get("peers"):
            return                                   # came from a peer: never on again
        ns = O.ns_of(message.msg_type, self.offers)
        offer = self.offers.get(ns)
        if not offer:
            return
        with self.lock:
            targets = [link for d, link in self.links.items()
                       if ns in self.wants.get(d, ()) and "read" in self.allowed(d, offer)]
        for link in targets:
            link.send("event", message={"type": message.msg_type, "data": message.data or {}})

    # ---- what this device borrows -----------------------------------------

    def recompute(self):
        """Which lender for which namespace, and listen for those requests."""
        with self.lock:
            offered = {}
            for d, info in self.known.items():
                if d == self.device:
                    continue
                for ns, offer in info.get("offers", {}).items():
                    if not offer.get("addressed"):     # sent, never lent by one (below)
                        offered.setdefault(ns, []).append(d)
            new, alongside = {}, set()
            for ns, lenders in offered.items():
                if ns in self.offers:
                    continue
                if self.has_locally(ns):
                    if not any(self.known[d]["offers"][ns].get("alongside") for d in lenders):
                        continue
                    alongside.add(ns)
                    lenders = [d for d in lenders if self.known[d]["offers"][ns].get("alongside")]
                cfg = self.borrow_cfg(ns) or {}
                # an opt-in offer (the house's assistant) only when turned on here
                opt_in = any(self.known[d]["offers"][ns].get("opt_in") for d in lenders)
                if not cfg.get("enabled", not opt_in):
                    continue
                # My devices first, then the house
                order = sorted(lenders, key=lambda d: (self.known[d].get("group") != "mine", d))
                online = [d for d in order if d in self.links]
                # one that lent but didn't answer waits while another can
                online = [d for d in online if not self._passed_over(d)] or online
                chosen = cfg.get("from")
                if chosen in lenders and (chosen in online or not online):
                    # the one chosen on the panel - while it is there and
                    # answers; else another that lends the same is used
                    new[ns] = chosen
                elif self.borrowed.get(ns) in online:
                    new[ns] = self.borrowed[ns]      # don't hop while it works
                else:
                    new[ns] = (online or order)[0]
            types = set()
            for ns, d in new.items():
                types.update(O.request_types(self.known[d]["offers"][ns]))
            # marked requests are answered even when nothing is borrowed
            for preset in O.PRESETS.values():
                if preset.get("alongside"):
                    types.update(O.request_types(O.clean(preset)))
            for t in self._borrow_types - types:
                self.bus.remove(t, self._borrower_request)
            for t in types - self._borrow_types:
                self.bus.on(t, self._borrower_request)
            self._borrow_types = types
            # addressed: what this device has itself, it may also send
            addressed = {t for o in self.offers.values() if o.get("addressed") for t in O.request_types(o)}
            for t in self._addressed_types - addressed:
                self.bus.remove(t, self._addressed_request)
            for t in addressed - self._addressed_types:
                self.bus.on(t, self._addressed_request)
            self._addressed_types = addressed
            moved = new != self.borrowed or alongside != self.alongside
            self.borrowed = new
            self.alongside = alongside
        if moved:
            self.hello_all()
            self.changed()

    def _borrower_request(self, message):
        context = message.context or {}
        if context.get("peers"):
            return
        marked = context.get("peers_borrow") is True
        with self.lock:
            ns = O.ns_of(message.msg_type, self.borrowed)
            lender = self.borrowed.get(ns) if ns else None
            link = self.links.get(lender)
            offer = self.known.get(lender, {}).get("offers", {}).get(ns) if lender else None
            beside = ns in self.alongside
        if lender is None:
            if marked:                              # for a lender, and there is none
                preset = O.clean(next((p for p in O.PRESETS.values()
                                       if message.msg_type.startswith(p["ns"] + ".")), None))
                self._fail(message, "not_borrowed", None, preset)
            return
        if beside and not marked:
            return                                  # this device answers it itself
        if link is None:
            self.note("out", lender, message.msg_type, False)
            if offer and self._no_answer(message, lender, offer, "peer_unavailable"):
                return
            return self._fail(message, "peer_unavailable", lender, offer)
        rid = uuid.uuid4().hex
        timeout = (offer or {}).get("timeout") or self.timeout
        timer = threading.Timer(timeout, self._timed_out, (rid,))
        timer.daemon = True
        with self.lock:
            self.pending[rid] = (message, timer, lender, offer, None)
        timer.start()
        if not link.send("request", id=rid, message=pack(message), timeout_ms=int(timeout * 1000)):
            self._finish(rid, error="peer_unavailable")

    def _timed_out(self, rid):
        self._finish(rid, error="peer_timeout")

    def _passed_over(self, device) -> bool:
        return time.monotonic() < self.passed_over.get(device, 0)

    def _no_answer(self, message, lender, offer, error) -> bool:
        """A lender didn't answer: pass it over for a while, and borrow from
        another device that lends the same, if there is one. A question is
        asked again there at once - so is anything that never reached the
        lender. Something to do that reached it and went unanswered is not:
        it may have been done, and twice may be wrong (a toggle). True when
        it was asked again."""
        with self.lock:
            self.passed_over[lender] = time.monotonic() + PASS_OVER
        self.recompute()
        with self.lock:
            ns = O.ns_of(message.msg_type, self.borrowed)
            other = self.borrowed.get(ns) if ns else None
        if not other or other == lender or (message.context or {}).get("peers_again"):
            return False
        if error != "peer_unavailable" and O.group_of(offer, message.msg_type) != "read":
            return False
        LOG.info(f"{NAME}: {self._who(lender)} didn't answer {message.msg_type}: asking {self._who(other)}")
        self._borrower_request(Message(message.msg_type, message.data,
                                       dict(message.context or {}, peers_again=True)))
        return True

    def _finish(self, rid, answer=None, error=None):
        with self.lock:
            entry = self.pending.pop(rid, None)
        if not entry:
            return
        message, timer, lender, offer, send = entry
        timer.cancel()
        data = (answer or {}).get("data") or {}
        ok = not error and data.get("ok", True) is not False
        self.note("out", lender, message.msg_type, ok)
        if error in NO_ANSWER and not send and offer and self._no_answer(message, lender, offer, error):
            return
        if not error:
            self.passed_over.pop(lender, None)          # it answers again
        if error:
            self._fail(message, error, lender, offer, send)
        else:
            # the answer type is the offer's, never what the lender says it is:
            # a lender can't make this device emit anything but the answer
            reply = message.reply(reply_type(offer, message), data)
            reply.context.update({"peers": self._from(lender, send)})
            self.bus.emit(reply)
        if send:
            code = error or ((data.get("error") or {}).get("code") if isinstance(data.get("error"), dict) else None)
            self._delivered(send, rid, lender, "delivered" if ok else
                            "refused" if code == "not_allowed" or not error else "unreachable")

    # ---- addressed: sent to a device, a room or everyone ------------------

    def _from(self, device, send=None) -> dict:
        peers = {"from": device}
        if send:
            peers.update(send=send, name=self._who(device))
        return peers

    def targets(self, ns, to) -> list:
        """The devices an addressed request for ns is for. ``to`` is a device
        id, a name, a room, "all", or a list of these. A name may be said
        inside a longer phrase ("the bedroom", "soveværelset" for
        "Soveværelse") - the device's name found in what was said, never the
        reverse, and the longest such name wins."""
        wanted = to if isinstance(to, (list, tuple, set)) else [to]
        with self.lock:
            able = {d: i for d, i in self.known.items()
                    if (i["offers"].get(ns) or {}).get("addressed")}
        found = []
        for w in (norm(x) for x in wanted):
            if not w:
                continue
            if w == "all":
                hits = list(able)
            else:
                hits = [d for d, i in able.items() if w in (norm(d), norm(i["name"]), norm(i.get("room")))]
            if not hits:
                inside = [(len(n), d) for d, i in able.items()
                          for n in (norm(i["name"]), norm(i.get("room"))) if len(n) >= 3 and n in w]
                longest = max((n for n, _ in inside), default=0)
                hits = [d for n, d in inside if n == longest]
            found.extend(d for d in hits if d not in found)
        return found

    def _addressed_request(self, message):
        context = message.context or {}
        if context.get("peers"):
            return                                  # came from a peer: for this device
        ns = O.ns_of(message.msg_type, self.offers)
        offer = self.offers.get(ns) if ns else None
        if not offer or not offer.get("addressed"):
            return
        send = str(context.get("peers_send") or uuid.uuid4().hex)
        devices = self.targets(ns, context.get("peers_to"))
        if not devices:
            self._fail(message, "not_found", None, offer, send)
            self.bus.emit(message.forward(SENT, {"id": send, "delivered": [], "unreachable": [], "refused": [],
                                                 "error": "not_found"}))
            return
        group = {"message": message, "left": set(), "ready": False,
                 "delivered": [], "unreachable": [], "refused": []}
        out = []
        with self.lock:
            self.sends[send] = group
            for d in devices:
                there = self.known[d]["offers"][ns]
                link = self.links.get(d)
                if link is None:
                    out.append((d, None, None, there))
                    continue
                rid = uuid.uuid4().hex
                timer = threading.Timer(there.get("timeout") or self.timeout, self._timed_out, (rid,))
                timer.daemon = True
                self.pending[rid] = (message, timer, d, there, send)
                group["left"].add(rid)
                out.append((d, link, rid, there))
        # every request is waited for before the first goes: an answer may
        # come back at once, and the send must not end before the last
        for d, link, rid, there in out:
            if link is None:
                self.note("out", d, message.msg_type, False)
                self._fail(message, "peer_unavailable", d, there, send)
                with self.lock:
                    group["unreachable"].append(d)
                continue
            entry = self.pending.get(rid)
            if entry is None:                       # the link went meanwhile: answered already
                continue
            entry[1].start()
            timeout_ms = int((there.get("timeout") or self.timeout) * 1000)
            if not link.send("request", id=rid, message=pack(message), timeout_ms=timeout_ms):
                self._finish(rid, error="peer_unavailable")
        with self.lock:
            group["ready"] = True
        self._maybe_sent(send)

    def _delivered(self, send, rid, device, how):
        with self.lock:
            group = self.sends.get(send)
            if not group:
                return
            group["left"].discard(rid)
            group[how].append(device)
        self._maybe_sent(send)

    def _maybe_sent(self, send):
        """The end of a send, once every device has answered or failed."""
        with self.lock:
            group = self.sends.get(send)
            if not group or not group["ready"] or group["left"]:
                return
            del self.sends[send]
        def who(devices):
            return [{"id": d, "name": self._who(d)} for d in devices]
        self.bus.emit(group["message"].forward(SENT, {
            "id": send, "delivered": who(group["delivered"]),
            "unreachable": who(group["unreachable"]), "refused": who(group["refused"])}))

    def note(self, direction, device, msg_type, ok):
        """One request to or from a peer, in the network log's format, so
        Guardian can say "asked the Pi by the router to turn off a light".
        Which device, which message type, ok or not - never the data.
        ``direction`` "out": this device asked; "in": it was asked (nothing
        left this device for that, so it isn't "sent out")."""
        self.bus.emit(Message(NETWORK_LOG, {
            "t": int(time.time() * 1000), "host": f"peer:{device}", "method": "PEER",
            "status": 200 if ok else 0, "bytes": 0, "who": NAME, "kind": "peer",
            "service": self._who(device), "peer": device, "direction": direction, "message": msg_type}))

    def _fail(self, message, code, lender, offer=None, send=None):
        data = {"ok": False, "error": {"code": code, "message": TEXT.get(code, code),
                                       "peer": self._who(lender) if lender else ""}}
        LOG.info(f"{NAME}: {message.msg_type}: {code} ({self._who(lender)})")
        # marked like an answer from the lender: a skill that waits for the
        # lender's answer (and not one from this device) gets this too
        reply = message.reply(reply_type(offer, message), data)
        reply.context.update({"peers": self._from(lender, send)})
        self.bus.emit(reply)

    def _borrower_event(self, link, frame):
        msg = unpack(frame.get("message") or {})
        ns = O.ns_of(msg.msg_type, self.borrowed)
        if not ns or self.borrowed.get(ns) != link.device:
            return
        offer = self.known.get(link.device, {}).get("offers", {}).get(ns)
        if not offer or msg.msg_type not in offer["events"] or O.never(msg.msg_type):
            return
        msg.context = {"peers": {"from": link.device}}
        self.bus.emit(msg)

    # ---- devices and links ------------------------------------------------

    def learn(self, device, name=None, kind=None, offers=None, group=None, room=None):
        """What is known about a device (from its file, or its hello)."""
        if device == self.device:
            return
        with self.lock:
            info = self.known.setdefault(device, {"name": device, "kind": "", "group": "", "room": "",
                                                  "offers": {}})
            if name:
                info["name"] = name
            if room is not None:
                info["room"] = str(room)[:40]
            if kind:
                info["kind"] = kind
            if group:
                info["group"] = group
            if offers is not None:
                cleaned = {}
                for offer in offers:
                    c = O.clean(offer)
                    if c:
                        cleaned[c["ns"]] = c
                info["offers"] = cleaned
        self.recompute()

    def forget(self, device):
        with self.lock:
            self.known.pop(device, None)
            link = self.links.get(device)
        if link:
            link.close()
        self.recompute()
        self.changed()

    def add_link(self, link):
        with self.lock:
            old = self.links.get(link.device)
            self.links[link.device] = link
        if old and old is not link:
            old.on_close = None
            old.close()
        link.on_frame = self._frame
        link.on_close = self._closed
        self._hello(link)
        self.recompute()
        self.changed()

    def _closed(self, link):
        with self.lock:
            if self.links.get(link.device) is link:
                del self.links[link.device]
            self.wants.pop(link.device, None)
            self._told.pop(link.device, None)
            lost = [rid for rid, entry in self.pending.items() if entry[2] == link.device]
        for rid in lost:
            self._finish(rid, error="peer_unavailable")
        self.recompute()
        self.changed()

    def _borrowing(self, device) -> list:
        """What this device uses from that one - and, for an addressed offer
        both have, may send there (so its page can say what this one may)."""
        with self.lock:
            borrowing = {ns for ns, d in self.borrowed.items() if d == device}
            there = (self.known.get(device) or {}).get("offers", {})
            borrowing.update(ns for ns, o in self.offers.items() if o.get("addressed") and ns in there)
            return sorted(borrowing)

    def _hello(self, link):
        borrowing = self._borrowing(link.device)
        with self.lock:
            self._told[link.device] = borrowing
            offers = O.shared(self.offers.values())
        link.send("hello", device=self.device, name=self.name, kind=self.kind, room=self.room,
                  offers=offers, borrowing=borrowing)

    def hello_all(self):
        with self.lock:
            links = list(self.links.values())
        for link in links:
            self._hello(link)

    def _frame(self, link, frame):
        op = frame.get("op")
        try:
            if op == "hello":
                with self.lock:
                    self.wants[link.device] = set(frame.get("borrowing") or [])
                self.learn(link.device, frame.get("name"), frame.get("kind"), frame.get("offers") or [],
                           room=frame.get("room") or "")
                # its offers known now: tell it again if that changes what is used there
                if self._told.get(link.device) != self._borrowing(link.device):
                    self._hello(link)
            elif op == "request":
                self._lender_request(link, frame)
            elif op == "response":
                with self.lock:
                    entry = self.pending.get(str(frame.get("id")))
                if entry and entry[2] == link.device:
                    self._finish(str(frame.get("id")), answer=frame.get("message") or {})
            elif op == "error":
                with self.lock:
                    entry = self.pending.get(str(frame.get("id")))
                if entry and entry[2] == link.device:
                    self._finish(str(frame.get("id")), error=str(frame.get("code") or "not_allowed"))
            elif op == "event":
                self._borrower_event(link, frame)
        except Exception as e:
            LOG.error(f"{NAME}: {op} from {self._who(link.device)}: {e}")

    def _who(self, device):
        return (self.known.get(device) or {}).get("name") or device

    def status(self) -> dict:
        with self.lock:
            return {
                "device": self.device, "name": self.name, "kind": self.kind,
                "devices": [{"id": d, "name": i["name"], "kind": i["kind"], "group": i["group"],
                             "room": i.get("room", ""), "online": d in self.links, "offers": sorted(i["offers"])}
                            for d, i in sorted(self.known.items(), key=lambda x: x[1]["name"].lower())],
                "offering": sorted(self.offers),
                "borrowing": dict(self.borrowed),
                "alongside": sorted(self.alongside),
            }

    def close(self):
        with self.lock:
            links = list(self.links.values())
        for link in links:
            link.on_close = None
            link.close()
        with self.lock:
            for entry in self.pending.values():
                entry[1].cancel()
            self.pending.clear()
            self.sends.clear()
