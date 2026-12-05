"""The calendar's and the lists' presets (docs/LENDING.md part 5)."""
from ovos_phal_plugin_peers import offers as O


def test_the_calendar_and_the_lists_can_be_lent():
    cal, lists = O.clean("ovos.calendar"), O.clean("ovos.lists")
    assert cal["requests"]["read"] == ["ovos.calendar.calendars.get", "ovos.calendar.events.get"]
    assert "ovos.calendar.event.add" in cal["requests"]["control"]
    assert "ovos.lists.item.add" in lists["requests"]["control"]
    assert cal["events"] == ["ovos.calendar.changed"] and lists["events"] == ["ovos.lists.changed"]
    assert not cal["opt_in"] and not lists["opt_in"]
    assert O.answer_type(cal, "ovos.calendar.events.get") == "ovos.calendar.events.get.response"


def test_the_houses_sources_and_its_panel_never_cross():
    cal = O.clean("ovos.calendar")
    asked = {t for g in O.GROUPS for t in cal["requests"][g]}
    assert cal["requests"]["admin"] == []
    assert not any(t.startswith(("ovos.calendar.panel.", "ovos.calendar.source")) for t in asked)
    assert "ovos.calendar.default.set" not in asked


# ---- alongside: the device's own calendar and the house's (SPEC.md 2.3) ----------------

from ovos_bus_client.message import Message  # noqa: E402

from tests.conftest import ask  # noqa: E402


class FakeCalendar:
    """A calendar manager: answers ovos.calendar.events.get, but never a request
    marked for a lender (ovos-PHAL-plugin-calendar does the same)."""

    def __init__(self, bus, title):
        self.bus, self.title, self.asked = bus, title, []
        for t in ("ovos.calendar.events.get", "ovos.calendar.calendars.get"):
            bus.on(t, self.answer)

    def answer(self, message):
        if (message.context or {}).get("peers_borrow"):
            return
        self.asked.append(message)
        self.bus.emit(message.response({"ok": True, "events": [{"title": self.title}]}))


def lend_calendar(house, tablet_has_its_own=True):
    house.house_cal = FakeCalendar(house.pi_bus, "Emils fodbold")
    if tablet_has_its_own:
        house.tab_cal = FakeCalendar(house.tab_bus, "Tandlæge")
        house.tab.has_locally = lambda ns: ns == "ovos.calendar"
    house.pi.set_offers({"ovos.home": O.clean("ovos.home"), "ovos.calendar": O.clean("ovos.calendar")})
    return house.connect()


def test_borrowed_alongside_the_devices_own(house):
    lend_calendar(house)
    assert house.tab.borrowed["ovos.calendar"] == "pi" and "ovos.calendar" in house.tab.alongside
    # an ordinary request stays on the device
    own = ask(house.tab_bus, "ovos.calendar.events.get", {"start": "a", "end": "b"})
    assert own.data["events"] == [{"title": "Tandlæge"}] and "peers" not in own.context
    assert house.house_cal.asked == []
    # the device's manager asking the house as one of its sources
    house.tab_bus.emit(Message("ovos.calendar.events.get", {"start": "a", "end": "b"}, {"peers_borrow": True}))
    marked = house.tab_bus.last("ovos.calendar.events.get.response.borrowed")
    assert marked.data["events"] == [{"title": "Emils fodbold"}] and marked.context["peers"]["from"] == "pi"
    # and not on the device's own answer type, where a skill may be waiting
    assert house.tab_bus.last("ovos.calendar.events.get.response").data["events"] == [{"title": "Tandlæge"}]
    # the house got an ordinary request: the mark is taken off there
    assert "peers_borrow" not in house.house_cal.asked[-1].context


def test_a_device_without_its_own_borrows_it_all(house):
    lend_calendar(house, tablet_has_its_own=False)
    assert "ovos.calendar" not in house.tab.alongside
    got = ask(house.tab_bus, "ovos.calendar.events.get", {"start": "a", "end": "b"})
    assert got.data["events"] == [{"title": "Emils fodbold"}]


def test_a_marked_request_with_no_lender_is_answered_at_once(house):
    FakeCalendar(house.tab_bus, "Tandlæge")
    house.tab.recompute()
    house.tab_bus.emit(Message("ovos.calendar.calendars.get", {}, {"peers_borrow": True}))
    got = house.tab_bus.last("ovos.calendar.calendars.get.response.borrowed")
    assert got.data["error"]["code"] == "not_borrowed"


def test_the_houses_music_can_be_lent():
    media = O.clean("ovos.media")
    assert media["requests"]["read"] == ["ovos.media.search", "ovos.media.featured"]
    assert media["groups"] == ["read"] and media["timeout"] == 6 and not media["alongside"]
