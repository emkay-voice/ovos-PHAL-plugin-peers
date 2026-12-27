"""The radio guide, read by the house for an Emkay in a browser (ovos-skill-radio, docs/bus.yaml)."""
from ovos_phal_plugin_peers import offers as O


def test_only_the_guide_can_be_asked_for():
    out = O.clean("ovos.radio.guide")
    assert out["requests"]["read"] == ["ovos.radio.guide.stations", "ovos.radio.guide.programmes"]
    assert not out["requests"]["control"] and not out["requests"]["admin"] and not out["events"]
    assert O.ns_of("ovos.radio.guide.stations", {"ovos.radio.guide": out}) == "ovos.radio.guide"


def test_the_panel_and_the_own_stations_never_cross():
    offers = {"ovos.radio.guide": O.clean("ovos.radio.guide")}
    assert not any(O.ns_of(f"ovos.radio.{t}", offers) for t in ("own.list", "settings", "play", "providers"))
