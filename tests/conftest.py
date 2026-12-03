"""Devices on fake buses, joined by loopback links: the bedroom tablet that
borrows, and the Pi by the router that lends the home."""
import pytest
from ovos_bus_client.message import Message
from ovos_utils.fakebus import FakeBus

from ovos_phal_plugin_peers import offers as O
from ovos_phal_plugin_peers.exchange import Exchange
from ovos_phal_plugin_peers.link import loopback


class Bus(FakeBus):
    def __init__(self):
        super().__init__()
        self.sent = []

    def emit(self, message):
        self.sent.append(message)
        super().emit(message)

    def last(self, msg_type):
        return next((m for m in reversed(self.sent) if m.msg_type == msg_type), None)

    def all(self, msg_type):
        return [m for m in self.sent if m.msg_type == msg_type]


class FakeHome:
    """Answers the home contract the way ovos-PHAL-plugin-home does: with
    message.response(), which keeps the context."""

    def __init__(self, bus):
        self.bus = bus
        self.asked = []
        for t in ("ovos.home.set", "ovos.home.get", "ovos.home.brand.pair"):
            bus.on(t, self.answer)

    def answer(self, message):
        self.asked.append(message)
        self.bus.emit(message.response({"ok": True, "results": [], "site": message.context.get("session", {}).get("site_id")}))


def ask(bus, msg_type, data=None, context=None):
    bus.emit(Message(msg_type, data or {}, context or {}))
    return bus.last(f"{msg_type}.response")


@pytest.fixture
def house():
    """pi lends ovos.home, tablet borrows it; .connect() links them."""
    class House:
        pass
    h = House()
    h.pi_bus, h.tab_bus = Bus(), Bus()
    h.home = FakeHome(h.pi_bus)
    h.pi = Exchange(h.pi_bus, "pi", "Pi by the router", offers={"ovos.home": O.clean("ovos.home")})
    h.tab = Exchange(h.tab_bus, "tab", "Bedroom tablet", kind="browser", timeout=0.3)

    def connect():
        to_pi, to_tab = loopback("tab", "pi")
        h.pi.add_link(to_tab)
        h.tab.add_link(to_pi)
        return to_pi
    h.connect = connect
    yield h
    h.pi.close()
    h.tab.close()
