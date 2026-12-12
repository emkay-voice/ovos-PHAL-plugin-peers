"""Addressed offers (SPEC.md 2.4): sent to a named device, a room or
everyone - the intercom's "send a message to the bedroom", "say it in the
kitchen" and "say it on all devices"."""
import time

import pytest
from ovos_bus_client.message import Message

from ovos_phal_plugin_peers import offers as O
from ovos_phal_plugin_peers.exchange import Exchange
from ovos_phal_plugin_peers.link import loopback
from tests.conftest import Bus
from tests.test_plugin import Switchboard, make, settle, storage  # noqa: F401 (fixtures)

INTERCOM = "ovos.intercom"


class FakeIntercom:
    """The intercom skill on a device: answers a message from a peer with
    message.response(), and leaves its own device's sends alone."""

    def __init__(self, bus, ok=True):
        self.bus = bus
        self.ok = ok
        self.heard = []
        bus.on("ovos.intercom.message", self.message)
        bus.on("ovos.intercom.ping", lambda m: bus.emit(m.response({"ok": True})))

    def message(self, message):
        if not (message.context or {}).get("peers"):
            return                              # sent from here: not for this device
        self.heard.append(message)
        self.bus.emit(message.response({"ok": self.ok}))


def device(device, name, room="", ok=True):
    bus = Bus()
    ex = Exchange(bus, device, name, offers={INTERCOM: O.clean(INTERCOM)}, timeout=0.3, room=room)
    return ex, FakeIntercom(bus, ok)


def join(a, b):
    to_b, to_a = loopback(a.device, b.device)
    a.add_link(to_b)
    b.add_link(to_a)
    return to_b


@pytest.fixture
def home():
    class Home:
        pass
    h = Home()
    h.living, h.living_ic = device("a-living", "Living room", "living room")
    h.bedroom, h.bedroom_ic = device("b-bed", "Soveværelse", "upstairs")
    h.kitchen, h.kitchen_ic = device("c-kit", "Kitchen tablet", "kitchen")
    join(h.living, h.bedroom)
    join(h.living, h.kitchen)
    yield h
    for ex in (h.living, h.bedroom, h.kitchen):
        ex.close()


def send(ex, to, text="dinner is ready", send_id="s1"):
    ex.bus.emit(Message("ovos.intercom.message", {"text": text},
                        {"peers_to": to, "peers_send": send_id, "session": {"site_id": "living"}}))
    return ex.bus.last("ovos.peers.sent")


def test_an_addressed_offer_is_never_lent_by_one(home):
    assert home.living.borrowed == {}
    assert sorted(home.living.status()["offering"]) == [INTERCOM]


def test_to_a_named_device(home):
    sent = send(home.living, "the soveværelset")
    assert [m.data["text"] for m in home.bedroom_ic.heard] == ["dinner is ready"]
    assert home.kitchen_ic.heard == [] and home.living_ic.heard == []
    heard = home.bedroom_ic.heard[0]
    assert heard.context["peers"]["from"] == "a-living" and heard.context["peers"]["name"] == "Living room"
    assert "peers_to" not in heard.context
    assert sent.data == {"id": "s1", "delivered": [{"id": "b-bed", "name": "Soveværelse"}],
                         "unreachable": [], "refused": []}
    answer = home.living.bus.last("ovos.intercom.message.response")
    assert answer.data["ok"] is True
    assert answer.context["peers"] == {"from": "b-bed", "send": "s1", "name": "Soveværelse"}


def test_to_a_room_and_by_id(home):
    send(home.living, "kitchen")
    send(home.living, "b-bed", send_id="s2")
    assert len(home.kitchen_ic.heard) == 1 and len(home.bedroom_ic.heard) == 1


def test_to_all_one_answer_each(home):
    sent = send(home.living, "all")
    assert len(home.bedroom_ic.heard) == len(home.kitchen_ic.heard) == 1
    assert home.living_ic.heard == []                       # never to itself
    answers = home.living.bus.all("ovos.intercom.message.response")
    assert sorted(a.context["peers"]["from"] for a in answers) == ["b-bed", "c-kit"]
    assert sorted(d["id"] for d in sent.data["delivered"]) == ["b-bed", "c-kit"]


def test_a_name_no_device_has_is_not_found_at_once(home):
    sent = send(home.living, "garage")
    answer = home.living.bus.last("ovos.intercom.message.response")
    assert answer.data["ok"] is False and answer.data["error"]["code"] == "not_found"
    assert sent.data["error"] == "not_found" and sent.data["delivered"] == []


def test_a_device_that_is_away_is_unreachable(home):
    home.living.links["c-kit"].close()
    sent = send(home.living, "all")
    assert [d["id"] for d in sent.data["delivered"]] == ["b-bed"]
    assert sent.data["unreachable"] == [{"id": "c-kit", "name": "Kitchen tablet"}]
    failed = [a for a in home.living.bus.all("ovos.intercom.message.response") if a.data.get("ok") is False]
    assert failed[0].data["error"]["code"] == "peer_unavailable"
    assert failed[0].context["peers"]["from"] == "c-kit"


def test_no_answer_in_time_is_unreachable(home):
    home.kitchen.bus.remove_all_listeners("ovos.intercom.message")
    send(home.living, "kitchen")
    time.sleep(0.6)
    sent = home.living.bus.last("ovos.peers.sent")
    assert sent.data["unreachable"] == [{"id": "c-kit", "name": "Kitchen tablet"}]


def test_the_receiver_decides_who_may_send(home):
    home.bedroom.allowed = lambda device, offer: {"read"}   # may receive, not be sent to from here
    sent = send(home.living, "all")
    assert home.bedroom_ic.heard == []
    assert sent.data["refused"] == [{"id": "b-bed", "name": "Soveværelse"}]
    assert [d["id"] for d in sent.data["delivered"]] == ["c-kit"]


def test_a_receiver_that_says_no_is_refused():
    living, _ = device("a-living", "Living room")
    busy, ic = device("b-bed", "Bedroom", ok=False)
    join(living, busy)
    sent = send(living, "bedroom")
    assert len(ic.heard) == 1 and sent.data["refused"] == [{"id": "b-bed", "name": "Bedroom"}]


def test_never_speak_or_an_utterance(home):
    """Only the offer's own request crosses, whatever a sender puts on the link."""
    link = home.living.links["b-bed"]
    got = []
    link.on_frame = lambda l, f: got.append(f)
    for t in ("speak", "recognizer_loop:utterance", "ovos.intercom.anything"):
        link.send("request", id=t, message={"type": t, "data": {"utterance": "unlock the door"}})
    assert [f["code"] for f in got] == ["not_offered"] * 3
    assert home.bedroom.bus.last("speak") is None
    assert home.bedroom.bus.last("recognizer_loop:utterance") is None


def test_a_device_without_the_offer_neither_sends_nor_receives():
    bus = Bus()
    plain = Exchange(bus, "z-plain", "Plain", timeout=0.3)
    living, _ = device("a-living", "Living room")
    join(living, plain)
    assert living.targets(INTERCOM, "plain") == []
    bus.emit(Message("ovos.intercom.message", {"text": "hi"}, {"peers_to": "living room"}))
    assert bus.last("ovos.peers.sent") is None and bus.last("ovos.intercom.message.response") is None


def test_hello_says_what_may_be_sent(home):
    """The receiver lists who sends to it, so the house can set what they may."""
    assert INTERCOM in home.bedroom.wants["a-living"]


# -- whole devices -------------------------------------------------------------

def _intercom_devices(make, storage, connector=None, other=None):
    pi = make("Living room", "a-pi", {"room": "living room"}, connector=connector)
    tab = make("Bedroom", "b-tab", connector=other)
    for d in (pi, tab):
        d._has_locally = lambda ns: False
        d._installed = lambda ns: ns == INTERCOM
        d.ic = FakeIntercom(d.bus)
        d.probe()
    ask = lambda d, t, data=None: (d.bus.emit(Message(t, data or {})), d.bus.last(f"{t}.response"))[1]  # noqa: E731
    ask(pi, "ovos.peers.house.setup", storage)
    ask(tab, "ovos.peers.house.join", {"code": ask(pi, "ovos.peers.house.pair").data["code"]})
    return pi, tab


def test_offered_where_the_intercom_answers(make, storage):
    pi, tab = _intercom_devices(make, storage)
    assert INTERCOM in pi.exchange.offers and INTERCOM in tab.exchange.offers
    settle(pi, tab)
    assert tab.exchange.known["a-pi"]["room"] == "living room"
    tab.bus.emit(Message("ovos.intercom.message", {"text": "hi"}, {"peers_to": "living room"}))
    assert [m.data["text"] for m in pi.ic.heard] == ["hi"]
    # turned off on the panel: neither offered nor sent
    pi.bus.emit(Message("ovos.peers.offer.update", {"ns": INTERCOM, "offer": False}))
    assert INTERCOM not in pi.exchange.offers


def test_the_house_decides_who_may_send(make, storage):
    pi, tab = _intercom_devices(make, storage)
    settle(pi, tab)
    pi.bus.emit(Message("ovos.peers.permit", {"device": "b-tab", "ns": INTERCOM, "groups": ["read"]}))
    tab.bus.emit(Message("ovos.intercom.message", {"text": "hi"}, {"peers_to": "all"}))
    assert pi.ic.heard == []
    assert tab.bus.last("ovos.peers.sent").data["refused"] == [{"id": "a-pi", "name": "Living room"}]
    rows = pi.bus.last("ovos.peers.permit.response").data["permits"]
    assert {"permit": f"b-tab/{INTERCOM}", "access": "read"}.items() <= rows[0].items()


def test_real_webrtc_to_all(make, storage):
    """Two devices on real WebRTC (no STUN): "say it on all devices"."""
    pytest.importorskip("aiortc")
    from ovos_phal_plugin_peers.webrtc import AiortcConnector
    pi, pc = _intercom_devices(make, storage, AiortcConnector(), AiortcConnector())
    deadline = time.time() + 20
    while "a-pi" not in pc.exchange.links and time.time() < deadline:
        pi.look()
        pc.look()
        time.sleep(0.2)
    assert "a-pi" in pc.exchange.links, "never connected"
    time.sleep(0.3)                             # the hellos
    pc.bus.emit(Message("ovos.intercom.message", {"text": "dinner is ready"},
                        {"peers_to": "all", "peers_send": "w1"}))
    deadline = time.time() + 5
    while pc.bus.last("ovos.peers.sent") is None and time.time() < deadline:
        time.sleep(0.05)
    sent = pc.bus.last("ovos.peers.sent").data
    assert sent == {"id": "w1", "delivered": [{"id": "a-pi", "name": "Living room"}],
                    "unreachable": [], "refused": []}
    assert [m.data["text"] for m in pi.ic.heard] == ["dinner is ready"]
    assert pi.ic.heard[0].context["peers"]["name"] == "Bedroom"


# -- send only: a device that takes no messages (a Home with no speaker) ------

def test_a_send_only_device_sends_but_is_never_sent_to():
    living, living_ic = device("a-living", "Living room")
    bus = Bus()
    home = Exchange(bus, "h-home", "Emkay Home", offers={INTERCOM: dict(O.clean(INTERCOM), send_only=True)},
                    timeout=0.3)
    home_ic = FakeIntercom(bus)
    link = join(living, home)
    # the others never learn it takes messages
    assert INTERCOM not in living.known["h-home"]["offers"]
    assert living.targets(INTERCOM, "all") == []
    # it sends all the same
    sent = send(home, "living room")
    assert [m.data["text"] for m in living_ic.heard] == ["dinner is ready"]
    assert sent.data["delivered"] == [{"id": "a-living", "name": "Living room"}]
    # and refuses what is sent to it anyway
    got = []
    link.on_frame = lambda l, f: got.append(f)
    link.send("request", id="x", message={"type": "ovos.intercom.message", "data": {"text": "hi"}})
    assert got[-1]["code"] == "not_offered" and home_ic.heard == []


def test_a_skill_that_takes_no_messages_makes_the_offer_send_only(make, storage):
    pi, tab = _intercom_devices(make, storage)
    pi.bus.remove_all_listeners("ovos.intercom.ping")
    pi.bus.on("ovos.intercom.ping", lambda m: pi.bus.emit(m.response({"ok": True, "receive": False})))
    pi.probe()
    assert pi.exchange.offers[INTERCOM]["send_only"] is True
    settle(pi, tab)
    assert INTERCOM not in tab.exchange.known["a-pi"]["offers"]
    pi.bus.emit(Message("ovos.intercom.message", {"text": "hi"}, {"peers_to": "bedroom"}))
    assert [m.data["text"] for m in tab.ic.heard] == ["hi"]
