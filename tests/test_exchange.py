import time

from ovos_bus_client.message import Message

from ovos_phal_plugin_peers import offers as O
from tests.conftest import ask


def test_borrowed_request_reaches_the_lender_and_comes_back(house):
    house.connect()
    assert house.tab.borrowed == {"ovos.home": "pi"}
    answer = ask(house.tab_bus, "ovos.home.set", {"set": {"on": False}},
                 {"session": {"site_id": "bedroom"}, "skill_id": "ovos-skill-home"})
    assert answer.data["ok"] is True
    # the lender's home saw the room it was said in
    assert answer.data["site"] == "bedroom"
    assert house.home.asked[-1].context["peers"]["from"] == "tab"
    # the skill gets it as a reply to its own message
    assert answer.context["session"]["site_id"] == "bedroom"


def test_offline_lender_is_said_by_name(house):
    house.tab.learn("pi", "Pi by the router", "ovos", [O.public(O.clean("ovos.home"))])
    answer = ask(house.tab_bus, "ovos.home.get")
    assert answer.data["ok"] is False
    assert answer.data["error"]["code"] == "peer_unavailable"
    assert answer.data["error"]["peer"] == "Pi by the router"


def test_no_answer_times_out(house):
    house.connect()
    house.pi_bus.remove_all_listeners("ovos.home.get")
    house.tab_bus.emit(Message("ovos.home.get"))
    time.sleep(0.6)
    assert house.tab_bus.last("ovos.home.get.response").data["error"]["code"] == "peer_timeout"


def test_admin_is_not_lent_by_default(house):
    house.connect()
    answer = ask(house.tab_bus, "ovos.home.brand.pair", {"brand": "dirigera"})
    assert answer.data["error"]["code"] == "not_allowed"
    assert not [m for m in house.home.asked if m.msg_type == "ovos.home.brand.pair"]


def test_events_go_to_whoever_borrows_and_never_back(house):
    house.connect()
    house.pi_bus.emit(Message("ovos.home.event", {"type": "leak.detected", "severity": "alarm"}))
    got = house.tab_bus.last("ovos.home.event")
    assert got.data["type"] == "leak.detected"
    assert got.context["peers"]["from"] == "pi"
    assert len(house.pi_bus.all("ovos.home.event")) == 1


def test_a_device_with_its_own_home_borrows_nothing(house):
    house.tab.has_locally = lambda ns: ns == "ovos.home"
    house.connect()
    assert house.tab.borrowed == {}
    house.tab_bus.emit(Message("ovos.home.get"))
    assert house.tab_bus.last("ovos.home.get.response") is None


def test_borrowing_can_be_turned_off(house):
    house.tab.borrow_cfg = lambda ns: {"enabled": False}
    house.connect()
    assert house.tab.borrowed == {}
    house.pi_bus.emit(Message("ovos.home.changed", {"devices": []}))
    assert house.tab_bus.last("ovos.home.changed") is None


def test_link_lost_while_waiting(house):
    link = house.connect()
    house.pi_bus.remove_all_listeners("ovos.home.get")
    house.tab_bus.emit(Message("ovos.home.get"))
    link.close()
    assert house.tab_bus.last("ovos.home.get.response").data["error"]["code"] == "peer_unavailable"


def test_what_is_heard_and_said_can_never_be_offered():
    offer = O.clean({"ns": "ovos.home", "requests": {"read": ["ovos.home.get", "speak", "mycroft.skills.foo",
                                                              "ovos.other.thing"]},
                     "events": ["recognizer_loop:utterance", "ovos.home.changed"]})
    assert offer["requests"]["read"] == ["ovos.home.get"]
    assert offer["events"] == ["ovos.home.changed"]
    assert O.clean({"ns": "recognizer_loop"}) is None
    assert O.clean({"ns": "ovos.sync"}) is None


def test_a_lender_refuses_what_it_does_not_offer(house):
    link = house.connect()
    got = []
    link.on_frame = lambda l, f: got.append(f)
    link.send("request", id="x1", message={"type": "speak", "data": {"utterance": "hi"}})
    assert got[-1] == {"v": 1, "op": "error", "id": "x1", "code": "not_offered"}
    assert house.pi_bus.last("speak") is None


def test_guardian_hears_what_crossed_on_both_devices(house):
    house.connect()
    ask(house.tab_bus, "ovos.home.set", {"set": {"on": False}, "secret": "not in the log"})
    out = house.tab_bus.last("ovos.network.request").data
    came = house.pi_bus.last("ovos.network.request").data
    assert out["direction"] == "out" and out["service"] == "Pi by the router" and out["status"] == 200
    assert came["direction"] == "in" and came["service"] == "Bedroom tablet"
    assert out["message"] == came["message"] == "ovos.home.set"
    assert out["kind"] == "peer" and "not in the log" not in str(out) + str(came)


def test_guardian_hears_a_lender_that_is_away(house):
    house.tab.learn("pi", "Pi by the router", "ovos", [O.public(O.clean("ovos.home"))])
    ask(house.tab_bus, "ovos.home.get")
    assert house.tab_bus.last("ovos.network.request").data["status"] == 0


def _work_pc(house):
    """A device of mine that says it lends the home - and has none (an old
    Emkay in a browser): it comes before the house, and never answers."""
    from ovos_phal_plugin_peers.exchange import Exchange
    from ovos_phal_plugin_peers.link import loopback
    from tests.conftest import Bus
    pc = Exchange(Bus(), "pc", "Arbejds-PC", kind="browser", offers={"ovos.home": O.clean("ovos.home")})
    to_pc, to_tab = loopback("tab", "pc")
    pc.add_link(to_tab)
    house.tab.add_link(to_pc)
    house.tab.learn("pc", group="mine")
    house.connect()
    house.tab.recompute()
    return pc


def test_a_question_goes_to_another_lender_when_one_doesnt_answer(house):
    pc = _work_pc(house)
    assert house.tab.borrowed["ovos.home"] == "pc"
    house.tab_bus.emit(Message("ovos.home.get"))
    time.sleep(0.6)
    answer = house.tab_bus.last("ovos.home.get.response")
    assert answer.data["ok"] is True                    # from the house
    assert house.home.asked[-1].msg_type == "ovos.home.get"
    assert "peers_again" not in house.home.asked[-1].context
    # and from now on the house is asked first
    assert house.tab.borrowed["ovos.home"] == "pi"
    assert ask(house.tab_bus, "ovos.home.set", {"set": {"on": False}}).data["ok"] is True
    pc.close()


def test_something_to_do_is_not_done_twice(house):
    pc = _work_pc(house)
    house.tab_bus.emit(Message("ovos.home.set", {"set": {"on": False}}))
    time.sleep(0.6)
    answer = house.tab_bus.last("ovos.home.set.response")
    assert answer.data["error"]["code"] == "peer_timeout"
    assert answer.data["error"]["peer"] == "Arbejds-PC"
    assert not house.home.asked                         # it may have been done there
    assert house.tab.borrowed["ovos.home"] == "pi"      # said again, it goes to the house
    assert ask(house.tab_bus, "ovos.home.set", {"set": {"on": False}}).data["ok"] is True
    pc.close()


def test_one_that_answers_again_is_asked_again(house):
    pc = _work_pc(house)
    house.tab.passed_over["pc"] = 0                     # its time is up
    house.tab.recompute()
    assert house.tab.borrowed["ovos.home"] == "pc"
    pc.close()


def test_a_chosen_lender_that_doesnt_answer_gives_way(house):
    """Borrowing the home chosen to be from Arbejds-PC: while it doesn't
    answer, the house's home is used - and the choice is kept."""
    pc = _work_pc(house)
    house.tab.borrow_cfg = lambda ns: {"enabled": True, "from": "pc"}
    house.tab.recompute()
    assert house.tab.borrowed["ovos.home"] == "pc"
    house.tab_bus.emit(Message("ovos.home.get"))
    time.sleep(0.6)
    assert house.tab_bus.last("ovos.home.get.response").data["ok"] is True
    assert house.tab.borrowed["ovos.home"] == "pi"
    pc.close()


def test_a_chosen_lender_that_is_away_gives_way(house):
    house.connect()
    house.tab.learn("pc", "Arbejds-PC", "browser", [O.public(O.clean("ovos.home"))], group="mine")
    house.tab.borrow_cfg = lambda ns: {"enabled": True, "from": "pc"}
    house.tab.recompute()
    assert house.tab.borrowed["ovos.home"] == "pi"
