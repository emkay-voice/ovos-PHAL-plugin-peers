"""The television's channels and guide, read by the house for an Emkay in a browser (ovos-skill-tv, docs/bus.yaml)."""
from ovos_phal_plugin_peers import offers as O


def test_only_the_guide_can_be_asked_for():
    out = O.clean("ovos.tv.guide")
    assert out["requests"]["read"] == ["ovos.tv.guide.channels", "ovos.tv.guide.programmes", "ovos.tv.guide.listed"]
    assert not out["requests"]["control"] and not out["requests"]["admin"] and not out["events"]
    assert O.ns_of("ovos.tv.guide.channels", {"ovos.tv.guide": out}) == "ovos.tv.guide"


def test_the_panel_and_the_own_channels_never_cross():
    offers = {"ovos.tv.guide": O.clean("ovos.tv.guide")}
    assert not any(O.ns_of(f"ovos.tv.{t}", offers) for t in ("own.list", "own.add", "show", "providers", "provider.turn", "channels"))
