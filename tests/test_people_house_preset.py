"""The people of the house, for a device that thinks for itself (ovos-people-plugin, docs/bus.yaml)."""
from ovos_phal_plugin_peers import offers as O


def test_a_device_asks_who_there_is_and_says_who_is_at_it():
    out = O.clean("ovos.people.house")
    assert O.request_types(out) == ["ovos.people.house.get", "ovos.people.house.here.set", "ovos.people.house.confirm", "ovos.people.house.add"]
    assert out["events"] == ["ovos.people.house.changed"] and not out["opt_in"]


def test_the_list_itself_and_who_is_elsewhere_never_cross():
    offers = {"ovos.people.house": O.clean("ovos.people.house")}
    assert not any(O.ns_of(f"ovos.people.{t}", offers) for t in
                   ("get", "set", "remove", "pictures.set", "device.set", "vouch", "recognised", "confirm", "here.set", "here.changed"))
