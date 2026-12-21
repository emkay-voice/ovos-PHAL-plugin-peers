"""Whole devices: groups in a folder storage, connected by a pretend
connector (or real WebRTC, at the end)."""
import json
import time

import pytest
from ovos_bus_client.message import Message

from ovos_phal_plugin_peers import PeersPlugin
from ovos_phal_plugin_peers.link import loopback
from tests.conftest import Bus, FakeHome, ask


class Switchboard:
    """Connectors that 'connect' in this process: accept() makes a loopback."""

    def __init__(self):
        self.connectors = {}

    def connector(self, device):
        board = self

        class Fake:
            on_link = None

            def offer(self, to):
                return f"offer {device}>{to}"

            def answer(self, to, sdp):
                return f"answer {device}>{to}"

            def accept(self, to, sdp):
                mine, theirs = loopback(device, to)        # mine: device's link to `to`
                board.connectors[to].on_link(theirs)
                self.on_link(mine)

            def close(self):
                pass

        c = Fake()
        self.connectors[device] = c
        return c


@pytest.fixture
def make(tmp_path):
    board = Switchboard()
    made = []

    def make(name, device, config=None, mine=None, connector=None):
        home = tmp_path / name
        home.mkdir()
        sync = home / "sync-state.json"
        sync.write_text(json.dumps(dict({"device": device, "name": name}, **(mine or {}))))
        d = PeersPlugin(bus=Bus(), config=dict(config or {}), state=home / "peers", sync_file=sync,
                        connector=connector or board.connector(device), auto=False)
        made.append(d)
        return d

    yield make
    for d in made:
        d.shutdown()


def settle(*devices, rounds=4):
    for _ in range(rounds):
        for d in devices:
            d.look()


@pytest.fixture
def storage(tmp_path):
    return {"type": "folder", "path": str(tmp_path / "storage")}


def test_the_house_lends_the_home_to_a_tablet(make, storage):
    pi = make("Pi by the router", "a-pi", {"offer": ["ovos.home"]})
    tab = make("Bedroom tablet", "b-tab")
    tab._has_locally = pi._has_locally = lambda ns: False
    FakeHome(pi.bus)
    assert "error" not in ask(pi.bus, "ovos.peers.house.setup", storage).data
    code = ask(pi.bus, "ovos.peers.house.pair").data["code"]
    assert code.startswith("OVOS-PEERS-HOUSE-1:")
    assert "error" not in ask(tab.bus, "ovos.peers.house.join", {"code": code}).data
    settle(pi, tab)
    status = ask(tab.bus, "ovos.peers.get").data
    assert status["borrowing"] == {"ovos.home": "a-pi"}
    assert status["devices"][0]["online"] is True and status["devices"][0]["group"] == "house"
    answer = ask(tab.bus, "ovos.home.set", {"set": {"on": True}}, {"session": {"site_id": "bedroom"}})
    assert answer.data["ok"] is True and answer.data["site"] == "bedroom"


def test_the_lender_decides_what_a_house_device_may_do(make, storage):
    pi = make("Pi", "a-pi", {"offer": ["ovos.home"]})
    tab = make("Guest room tablet", "b-tab")
    tab._has_locally = pi._has_locally = lambda ns: False
    FakeHome(pi.bus)
    ask(pi.bus, "ovos.peers.house.setup", storage)
    ask(tab.bus, "ovos.peers.house.join", {"code": ask(pi.bus, "ovos.peers.house.pair").data["code"]})
    settle(pi, tab)
    ask(pi.bus, "ovos.peers.permit", {"device": "b-tab", "ns": "ovos.home", "groups": ["read"]})
    assert ask(tab.bus, "ovos.home.get").data["ok"] is True
    assert ask(tab.bus, "ovos.home.set", {"set": {"on": True}}).data["error"]["code"] == "not_allowed"


def test_my_devices_come_from_sync(make, storage):
    from ovos_phal_plugin_sync import crypto
    mine = {"secret": crypto.new_secret(), "storage": storage}
    pc = make("Work PC", "a-pc", {"offer": ["ovos.home"]}, mine=mine)
    tab = make("Bedroom tablet", "b-tab", mine=mine)
    tab._has_locally = pc._has_locally = lambda ns: False
    settle(pc, tab)
    assert tab.exchange.borrowed == {"ovos.home": "a-pc"}
    assert tab.exchange.known["a-pc"]["group"] == "mine"


def test_a_lender_that_went_away_is_named(make, storage):
    pi = make("Pi by the router", "a-pi", {"offer": ["ovos.home"]})
    tab = make("Bedroom tablet", "b-tab")
    tab._has_locally = pi._has_locally = lambda ns: False
    ask(pi.bus, "ovos.peers.house.setup", storage)
    ask(tab.bus, "ovos.peers.house.join", {"code": ask(pi.bus, "ovos.peers.house.pair").data["code"]})
    settle(pi, tab)
    tab.exchange.links["a-pi"].close()
    answer = ask(tab.bus, "ovos.home.find", {"text": "lampen"})
    assert answer.data["error"] == {"code": "peer_unavailable", "peer": "Pi by the router",
                                    "message": answer.data["error"]["message"]}


def test_a_bad_code_is_refused(make):
    tab = make("Tablet", "b-tab")
    assert ask(tab.bus, "ovos.peers.house.join", {"code": "OVOS-SYNC-1:abc"}).data["error"] == "peers.err.code"


def test_leaving_the_house_forgets_its_devices(make, storage):
    pi = make("Pi", "a-pi", {"offer": ["ovos.home"]})
    tab = make("Tablet", "b-tab")
    tab._has_locally = pi._has_locally = lambda ns: False
    ask(pi.bus, "ovos.peers.house.setup", storage)
    ask(tab.bus, "ovos.peers.house.join", {"code": ask(pi.bus, "ovos.peers.house.pair").data["code"]})
    settle(pi, tab)
    status = ask(tab.bus, "ovos.peers.house.leave").data
    assert status["devices"] == [] and status["borrowing"] == {} and status["house"] is False
    tab.bus.emit(Message("ovos.home.get"))
    assert tab.bus.last("ovos.home.get.response") is None


def test_real_webrtc_through_the_storage(make, storage):
    """Two devices, real WebRTC (no STUN), meeting only through the sealed
    files in the storage - as a Pi and a PC on the same LAN would."""
    pytest.importorskip("aiortc")
    from ovos_phal_plugin_peers.webrtc import AiortcConnector
    pi = make("Pi", "a-pi", {"offer": ["ovos.home"]}, connector=AiortcConnector())
    pc = make("PC", "b-pc", connector=AiortcConnector())
    pc._has_locally = pi._has_locally = lambda ns: False
    FakeHome(pi.bus)
    ask(pi.bus, "ovos.peers.house.setup", storage)
    ask(pc.bus, "ovos.peers.house.join", {"code": ask(pi.bus, "ovos.peers.house.pair").data["code"]})
    deadline = time.time() + 20
    while "a-pi" not in pc.exchange.links and time.time() < deadline:
        pi.look()
        pc.look()
        time.sleep(0.2)
    assert "a-pi" in pc.exchange.links, "never connected"
    time.sleep(0.3)                            # the hellos
    pc.bus.emit(Message("ovos.home.set", {"set": {"on": False}}, {"session": {"site_id": "office"}}))
    deadline = time.time() + 5
    while pc.bus.last("ovos.home.set.response") is None and time.time() < deadline:
        time.sleep(0.05)
    assert pc.bus.last("ovos.home.set.response").data["site"] == "office"


def test_a_connector_given_later(make, storage):
    """Emkay hands its connector (the page's WebRTC) over after the start."""
    board = Switchboard()
    pi = make("Pi", "a-pi", {"offer": ["ovos.home"]}, connector=board.connector("a-pi"))
    tab = make("Tablet", "b-tab")
    tab.connector = None                      # Emkay before the page is there
    tab._has_locally = pi._has_locally = lambda ns: False
    ask(pi.bus, "ovos.peers.house.setup", storage)
    ask(tab.bus, "ovos.peers.house.join", {"code": ask(pi.bus, "ovos.peers.house.pair").data["code"]})
    settle(pi, tab)
    assert ask(tab.bus, "ovos.peers.get").data["connects"] is False and not tab.exchange.links
    tab.use_connector(board.connector("b-tab"))
    settle(pi, tab)
    assert "a-pi" in tab.exchange.links


def test_joining_the_house_with_a_name(make, storage):
    pi = make("Pi", "a-pi", {"offer": ["ovos.home"]})
    tab = make("This device", "b-tab")
    (tab.sync_file).write_text("{}")             # no My Emkay: no name from it
    ask(pi.bus, "ovos.peers.house.setup", storage)
    code = ask(pi.bus, "ovos.peers.house.pair").data["code"]
    assert ask(tab.bus, "ovos.peers.house.join", {"code": code, "name": "Bedroom"}).data["name"] == "Bedroom"
    settle(pi, tab)
    assert pi.exchange.known["b-tab"]["name"] == "Bedroom"


def test_joining_with_the_houses_pairing_link(make, storage, monkeypatch):
    """A PC with no camera: the link from Emkay Home's Add an Emkay, pasted in
    the join form, is traded at the house for the code and the name."""
    import requests
    from urllib.parse import quote

    pi = make("Pi", "a-pi", {"offer": ["ovos.home"]})
    tab = make("This device", "b-tab")
    tab.sync_file.write_text("{}")
    ask(pi.bus, "ovos.peers.house.setup", storage)
    code = ask(pi.bus, "ovos.peers.house.pair").data["code"]
    asked = []

    class Answer:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"url": f"https://house.local/emkay/#house={quote(code)}&name=Arbejds-PC"}

    def post(url, json=None, timeout=None):
        asked.append((url, json))
        return Answer()
    monkeypatch.setattr(requests, "post", post)
    status = ask(tab.bus, "ovos.peers.house.join", {"code": "http://house.local/#t=abc123"}).data
    assert asked == [("https://house.local/api/redeem", {"code": "abc123", "think": "here"})]
    assert status["house"] is True and status["name"] == "Arbejds-PC"

    class Used(Answer):
        status_code = 410
    monkeypatch.setattr(requests, "post", lambda *a, **k: Used())
    assert ask(tab.bus, "ovos.peers.house.join", {"code": "http://house.local/#t=abc123"}).data["error"] == "peers.err.link"


def test_the_home_package_installed_but_not_running_still_borrows(make, storage):
    """An Emkay has ovos-PHAL-plugin-home's package (ovos-skill-home brings
    it) but no home runs there: it must borrow the house's."""
    pi = make("Pi", "a-pi", {"offer": ["ovos.home"]})
    tab = make("Tablet", "b-tab")
    tab._installed = lambda ns: True
    FakeHome(pi.bus)
    ask(pi.bus, "ovos.peers.house.setup", storage)
    ask(tab.bus, "ovos.peers.house.join", {"code": ask(pi.bus, "ovos.peers.house.pair").data["code"]})
    settle(pi, tab)
    assert tab.exchange.borrowed == {"ovos.home": "a-pi"}
    assert ask(tab.bus, "ovos.home.set", {"set": {"on": False}}).data["ok"] is True


def test_a_home_that_runs_here_is_not_borrowed(make, storage):
    pi = make("Pi", "a-pi", {"offer": ["ovos.home"]})
    tab = make("Tablet", "b-tab")
    tab._installed = lambda ns: True
    FakeHome(tab.bus)                              # its own home answers
    ask(pi.bus, "ovos.peers.house.setup", storage)
    ask(tab.bus, "ovos.peers.house.join", {"code": ask(pi.bus, "ovos.peers.house.pair").data["code"]})
    settle(pi, tab)
    assert tab.exchange.borrowed == {}


def test_a_browser_lends_only_what_answers_in_it(make, storage):
    """An Emkay in a browser that was told to lend the home - it has none -
    lends nothing of it, and borrows the house's (emkay#398)."""
    pi = make("The house", "a-pi", {"offer": ["ovos.home"]})
    tab = make("Emkay", "b-tab")
    tab._browser = True
    pi._has_locally = lambda ns: ns == "ovos.home"
    FakeHome(pi.bus)
    # what its panel says, wrongly: lend the home and the house's scanner
    tab.bus.emit(Message("ovos.peers.offer.update", {"ns": "ovos.home", "offer": True}))
    tab.bus.emit(Message("ovos.peers.offer.update", {"ns": "ovos.netscan", "offer": True}))
    tab._installed = lambda ns: ns == "ovos.home"      # the package is there, nothing runs
    tab.probe()
    assert "ovos.home" not in tab.exchange.offers and "ovos.netscan" not in tab.exchange.offers
    ask(pi.bus, "ovos.peers.house.setup", storage)
    ask(tab.bus, "ovos.peers.house.join", {"code": ask(pi.bus, "ovos.peers.house.pair").data["code"]})
    settle(pi, tab)
    assert tab.exchange.borrowed.get("ovos.home") == "a-pi"
    assert ask(tab.bus, "ovos.home.get").data["ok"]


def test_a_browser_lends_what_does_answer_in_it(make):
    tab = make("Emkay", "b-tab")
    tab._browser = True
    tab.bus.on("ovos.calendar.calendars.get", lambda m: tab.bus.emit(m.response({"calendars": []})))
    tab.bus.emit(Message("ovos.peers.offer.update", {"ns": "ovos.calendar", "offer": True}))
    assert "ovos.calendar" not in tab.exchange.offers       # not asked yet
    tab._installed = lambda ns: ns == "ovos.calendar"
    tab.probe()
    assert "ovos.calendar" in tab.exchange.offers


def test_a_house_lends_what_it_is_told_to(make):
    pi = make("The house", "a-pi", {"offer": ["ovos.home"]})
    pi._installed = lambda ns: False
    pi.probe()
    assert "ovos.home" in pi.exchange.offers


def test_a_link_gone_on_the_other_side_is_made_again(make, storage):
    """An Emkay's page is reloaded: its end of the link is gone, the house's
    never heard. The Emkay's file says it isn't connected to the house, so
    the house drops its end and they connect again."""
    pi = make("The house", "a-pi", {"offer": ["ovos.home"]})
    tab = make("Emkay", "b-tab")
    tab._has_locally = pi._has_locally = lambda ns: False
    FakeHome(pi.bus)
    ask(pi.bus, "ovos.peers.house.setup", storage)
    ask(tab.bus, "ovos.peers.house.join", {"code": ask(pi.bus, "ovos.peers.house.pair").data["code"]})
    settle(pi, tab)
    assert "b-tab" in pi.exchange.links and "a-pi" in tab.exchange.links
    # the page is reloaded: only the Emkay's end goes
    gone = tab.exchange.links.pop("a-pi")
    gone.on_close = None
    tab.exchange.recompute()
    pi.groups["house"].since["b-tab"] -= 60              # the house's link came up a while ago
    settle(tab, pi, tab, pi, tab, pi)
    assert "a-pi" in tab.exchange.links
    assert pi.exchange.links["b-tab"] is not None
    assert ask(tab.bus, "ovos.home.get").data["ok"] is True


def test_a_device_says_who_it_is_connected_to(make, storage):
    pi = make("The house", "a-pi", {"offer": ["ovos.home"]})
    tab = make("Emkay", "b-tab")
    ask(pi.bus, "ovos.peers.house.setup", storage)
    ask(tab.bus, "ovos.peers.house.join", {"code": ask(pi.bus, "ovos.peers.house.pair").data["code"]})
    settle(pi, tab)
    assert tab.groups["house"]._own()["linked"] == ["a-pi"]


def test_a_group_made_before_the_connector_still_connects(make, storage):
    """A look while the plugin starts makes the group with no connector yet: it gets it at the next look."""
    pi = make("The house", "a-pi", {"offer": ["ovos.home"]})
    tab = make("Emkay", "b-tab")
    tab._has_locally = pi._has_locally = lambda ns: False
    FakeHome(pi.bus)
    ask(pi.bus, "ovos.peers.house.setup", storage)
    ask(tab.bus, "ovos.peers.house.join", {"code": ask(pi.bus, "ovos.peers.house.pair").data["code"]})
    connector, pi.connector = pi.connector, None
    pi.look()                                           # the group is made with no connector
    assert pi.groups["house"].connector is None
    pi.connector = connector                            # as __init__ sets it a moment later
    settle(pi, tab)
    assert "b-tab" in pi.exchange.links and ask(tab.bus, "ovos.home.get").data["ok"]
