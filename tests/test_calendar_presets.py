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
