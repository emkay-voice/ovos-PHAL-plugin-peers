"""Who is home and the internet, lent by the house (docs/LENDING.md part 5.1)."""
from ovos_bus_client.message import Message

from ovos_phal_plugin_peers import offers as O
from tests.conftest import ask


def test_asking_only_and_the_panel_never_crosses():
    scan = O.clean("ovos.netscan")
    assert scan["requests"]["read"] == ["ovos.netscan.presence.get", "ovos.netscan.internet.get",
                                        "ovos.netscan.devices.get", "ovos.netscan.scan"]
    assert scan["requests"]["control"] == [] and scan["requests"]["admin"] == []
    assert scan["groups"] == ["read"] and scan["timeout"] == 40
    asked = {t for g in O.GROUPS for t in scan["requests"][g]}
    assert not asked & {"ovos.netscan.follow", "ovos.netscan.unfollow", "ovos.netscan.reload"}
    assert not any(t.startswith("ovos.netscan.panel.") for t in asked)


def test_the_events_are_offers_of_their_own():
    presence, internet = O.clean("ovos.presence"), O.clean("ovos.internet")
    assert presence["events"] == ["ovos.presence.arrived", "ovos.presence.left"]
    assert internet["events"] == ["ovos.internet.lost", "ovos.internet.back"]
    assert O.request_types(presence) == [] and O.request_types(internet) == []
    # the probe asks the scanner, and stays on the device
    assert presence["probe"] == "ovos.netscan.presence.get"
    assert "probe" not in O.public(presence)


class FakeScanner:
    def __init__(self, bus):
        self.bus = bus
        bus.on("ovos.netscan.presence.get", self.presence)

    def presence(self, message):
        self.bus.emit(message.response({"devices": [{"id": "aa", "name": "Mor", "state": "home"}]}))


def lend_netscan(house):
    FakeScanner(house.pi_bus)
    house.pi.set_offers({ns: O.clean(ns) for ns in ("ovos.netscan", "ovos.presence", "ovos.internet")})
    return house.connect()


def test_the_tablet_asks_who_is_home(house):
    lend_netscan(house)
    assert {"ovos.netscan", "ovos.presence", "ovos.internet"} <= set(house.tab.borrowed)
    got = ask(house.tab_bus, "ovos.netscan.presence.get")
    assert got.data["devices"][0]["name"] == "Mor"


def test_mum_coming_home_reaches_the_tablet(house):
    lend_netscan(house)
    house.pi_bus.emit(Message("ovos.presence.arrived", {"id": "aa", "name": "Mor"}))
    house.pi_bus.emit(Message("ovos.internet.lost", {"cause": "provider"}))
    arrived = house.tab_bus.last("ovos.presence.arrived")
    assert arrived is not None and arrived.data["name"] == "Mor"
    assert house.tab_bus.last("ovos.internet.lost").data["cause"] == "provider"
    # and never back to the house
    assert len(house.pi_bus.all("ovos.presence.arrived")) == 1


def test_a_device_with_its_own_scanner_borrows_none_of_it(house):
    house.tab.has_locally = lambda ns: ns in ("ovos.netscan", "ovos.presence", "ovos.internet")
    lend_netscan(house)
    assert not {"ovos.netscan", "ovos.presence", "ovos.internet"} & set(house.tab.borrowed)
