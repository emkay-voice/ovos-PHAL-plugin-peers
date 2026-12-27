"""The house's speakers' preset (docs/LENDING.md part 3.4)."""
from ovos_phal_plugin_peers import offers as O


def test_the_speakers_can_be_lent():
    out = O.clean("ovos.media.output")
    assert out["requests"]["read"][:2] == ["ovos.media.output.get", "ovos.media.output.state"]
    assert "ovos.media.output.channels" in out["requests"]["read"]
    assert "ovos.media.output.play" in out["requests"]["control"]
    assert out["requests"]["admin"] == []
    assert out["events"] == ["ovos.media.output.changed"]
    assert O.answer_type(out, "ovos.media.output.play") == "ovos.media.output.play.response"


def test_the_speakers_panel_never_crosses():
    out = O.clean("ovos.media.output")
    assert not any(t.startswith("ovos.media.output.panel.") for g in O.GROUPS for t in out["requests"][g])


def test_the_music_and_the_speakers_are_two_offers():
    offers = {"ovos.media": O.clean("ovos.media"), "ovos.media.output": O.clean("ovos.media.output")}
    assert O.ns_of("ovos.media.output.play", offers) == "ovos.media.output"
    assert O.ns_of("ovos.media.search", offers) == "ovos.media"
