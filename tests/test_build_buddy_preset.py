"""Building instructions, found and drawn by the house for an Emkay in a browser (ovos-skill-build-buddy, house.py)."""
from ovos_phal_plugin_peers import offers as O


def test_only_the_instructions_can_be_asked_for():
    out = O.clean("ovos.build_buddy")
    assert out["requests"]["read"] == [f"ovos.build_buddy.source.{x}" for x in ("find", "open", "page")]
    assert not out["requests"]["control"] and not out["requests"]["admin"] and not out["events"]
    assert out["timeout"] == 90          # a LEGO booklet can be 40 MB


def test_a_build_is_never_started_from_another_device():
    offers = {"ovos.build_buddy": O.clean("ovos.build_buddy")}
    asked = {t for g in O.GROUPS for t in offers["ovos.build_buddy"]["requests"][g]}
    assert not asked & {"ovos.build_buddy.start", "ovos.build_buddy.offer"}
