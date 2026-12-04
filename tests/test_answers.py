"""An offer that names its answer (docs/LENDING.md part 2), and the house's
assistant: ovos.persona.query is answered on ovos.persona.answer."""
import time

from ovos_bus_client.message import Message

from ovos_phal_plugin_peers import offers as O
from tests.conftest import ask


class FakePersona:
    """Answers the way ovos-persona does (OVOS-PERSONA-1 §8.5/§8.7):
    message.reply(), which keeps the context."""

    def __init__(self, bus):
        self.bus = bus
        self.asked = []
        bus.on("ovos.persona.query", self.query)
        bus.on("ovos.persona.list", self.list)

    def query(self, message):
        self.asked.append(message)
        self.bus.emit(message.reply("ovos.persona.answer", {
            "persona_id": "llama", "utterance": message.data.get("utterance"),
            "response": "Around 300 million meters per second"}))

    def list(self, message):
        self.bus.emit(message.reply("ovos.persona.list.response",
                                    {"personas": [{"persona_id": "llama", "name": "llama"}]}))


def lend_persona(house, borrow=True):
    house.persona = FakePersona(house.pi_bus)
    house.pi.set_offers({"ovos.home": O.clean("ovos.home"), "ovos.persona": O.clean("ovos.persona")})
    if borrow:
        house.tab.borrow_cfg = lambda ns: {"enabled": True}
    return house.connect()


def test_the_preset_names_its_answer():
    offer = O.clean("ovos.persona")
    assert offer["answers"] == {"ovos.persona.query": "ovos.persona.answer"}
    assert O.answer_type(offer, "ovos.persona.query") == "ovos.persona.answer"
    assert O.answer_type(offer, "ovos.persona.list") == "ovos.persona.list.response"
    assert offer["opt_in"] is True and offer["timeout"] == 30
    assert O.public(offer)["answers"] == offer["answers"]


def test_an_answer_outside_the_namespace_or_never_is_left_out():
    offer = O.clean({"ns": "ovos.persona", "requests": {"read": ["ovos.persona.query", "ovos.persona.list"]},
                     "answers": {"ovos.persona.query": "speak", "ovos.persona.list": "ovos.other.answer",
                                 "ovos.persona.nope": "ovos.persona.answer"}})
    assert offer["answers"] == {}


def test_opt_in_is_not_borrowed_until_turned_on(house):
    lend_persona(house, borrow=False)
    assert "ovos.persona" not in house.tab.borrowed
    assert house.tab.borrowed.get("ovos.home") == "pi"          # the home is, as always
    house.tab.borrow_cfg = lambda ns: {"enabled": True}
    house.tab.recompute()
    assert house.tab.borrowed["ovos.persona"] == "pi"


def test_the_query_comes_back_on_its_answer_type(house):
    lend_persona(house)
    house.tab_bus.emit(Message("ovos.persona.query", {"persona_id": "llama", "utterance": "how fast is light"},
                               {"session": {"session_id": "s1", "site_id": "bedroom"}}))
    answer = house.tab_bus.last("ovos.persona.answer")
    assert answer.data["response"].startswith("Around 300")
    assert answer.context["peers"]["from"] == "pi"              # the house's, not this device's
    assert answer.context["session"]["site_id"] == "bedroom"
    assert house.tab_bus.last("ovos.persona.query.response") is None
    assert house.persona.asked[-1].context["peers"]["from"] == "tab"
    # Guardian: the request, not its answer type
    assert house.pi_bus.last("ovos.network.request").data["message"] == "ovos.persona.query"


def test_a_request_without_an_answer_name_still_uses_response(house):
    lend_persona(house)
    answer = ask(house.tab_bus, "ovos.persona.list")
    assert answer.data["personas"][0]["persona_id"] == "llama"


def test_a_lender_can_not_choose_what_the_borrower_emits(house):
    link = lend_persona(house)
    # the lender answers with a type of its own choosing: the borrower uses the offer's
    house.pi_bus.remove_all_listeners("ovos.persona.query")
    house.pi_bus.on("ovos.persona.query", lambda m: house.pi_bus.emit(m.reply("ovos.persona.answer", {"response": "hi"})))
    sent = []
    real = house.pi.links["tab"].send

    def forge(op, **kw):
        if op == "response":
            kw["message"] = dict(kw["message"], type="speak")
        sent.append(op)
        return real(op, **kw)
    house.pi.links["tab"].send = forge
    house.tab_bus.emit(Message("ovos.persona.query", {"utterance": "x"}))
    assert house.tab_bus.last("speak") is None
    assert house.tab_bus.last("ovos.persona.answer").data["response"] == "hi"


def test_an_unavailable_house_answers_on_the_answer_type(house):
    house.tab.borrow_cfg = lambda ns: {"enabled": True}
    house.tab.learn("pi", "Emkay Home", "ovos", [O.public(O.clean("ovos.persona"))])
    house.tab_bus.emit(Message("ovos.persona.query", {"utterance": "x"}))
    answer = house.tab_bus.last("ovos.persona.answer")
    assert answer.data["ok"] is False and answer.data["error"]["code"] == "peer_unavailable"
    assert answer.context["peers"]["from"] == "pi"


def test_the_offer_timeout_is_used(house):
    lend_persona(house)
    house.pi_bus.remove_all_listeners("ovos.persona.query")
    house.tab.known["pi"]["offers"]["ovos.persona"]["timeout"] = 0.2
    house.tab_bus.emit(Message("ovos.persona.query", {"utterance": "x"}))
    time.sleep(0.5)
    assert house.tab_bus.last("ovos.persona.answer").data["error"]["code"] == "peer_timeout"


def test_another_reply_with_the_same_context_is_not_the_answer(house):
    lend_persona(house)
    house.pi_bus.remove_all_listeners("ovos.persona.list")
    # something on the house replies to the list request with another type first
    house.pi_bus.on("ovos.persona.list", lambda m: (
        house.pi_bus.emit(m.reply("ovos.persona.answer", {"response": "not this"})),
        house.pi_bus.emit(m.reply("ovos.persona.list.response", {"personas": []}))))
    answer = ask(house.tab_bus, "ovos.persona.list")
    assert answer.data == {"personas": []}
