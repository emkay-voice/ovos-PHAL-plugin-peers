"""The page in ovos-control-panel, described in controlpanel.json: the file, its
words in every language, and what it asks of the plugin's answers."""
import json
import re
from pathlib import Path

from tests.conftest import FakeHome, ask
from tests.test_plugin import make, settle, storage  # noqa: F401 - fixtures

PKG = Path(__file__).resolve().parents[1] / "ovos_phal_plugin_peers"
TEXT = (PKG / "controlpanel.json").read_text(encoding="utf-8")
PAGE = json.loads(TEXT)
MESSAGES = {"ovos.peers.get", "ovos.peers.test", "ovos.peers.house.leave", "ovos.peers.offer.update",
            "ovos.peers.borrow.update", "ovos.peers.permit", "ovos.peers.house.pair", "ovos.peers.house.join",
            "ovos.peers.house.setup", "ovos.peers.reload", "ovos.peers.form"}


def test_own_messages_and_an_icon():
    assert PAGE["controlpanel"] == 1 and PAGE["bus"] == "ovos.peers."
    assert (PKG / PAGE["icon"]).read_text().startswith("<svg")
    sent = set(re.findall(r'"(?:query|send|download|reload)": "([^"]+)"', TEXT))
    assert sent == MESSAGES


def test_every_language_has_every_word():
    files = {p.parent.name: json.loads(p.read_text(encoding="utf-8")) for p in (PKG / "locale").glob("*/controlpanel.json")}
    assert len(files) == 14
    keys = set(files["en-US"])
    for lang, table in files.items():
        assert set(table) == keys, lang
        assert all(v.strip() for v in table.values()), lang
        for k, v in table.items():   # the same values in every language
            assert set(re.findall(r"\{[^}]+\}", v)) == set(re.findall(r"\{[^}]+\}", files["en-US"][k])), (lang, k)
    texts = TEXT + "".join(files["en-US"].values())
    used = set(re.findall(r'"(peers\.[\w.]+)"', TEXT))
    labelled = {k for k in keys if re.match(r"peers\.(member|group|kind|state|access|offer|err)\.", k)}
    assert used | labelled == keys, "every word is used, and every one used is there"
    for template in re.findall(r"\{\w+@(peers\.\w+)\}", texts):
        assert any(k.startswith(template + ".") for k in keys), template


def test_the_answers_have_what_the_page_shows(make, storage):  # noqa: F811
    pi = make("Pi by the router", "a-pi", {"offer": ["ovos.home"]})
    tab = make("Bedroom tablet", "b-tab")
    tab._has_locally = pi._has_locally = lambda ns: False
    FakeHome(pi.bus)
    ask(pi.bus, "ovos.peers.house.setup", storage)
    ask(tab.bus, "ovos.peers.house.join", {"code": ask(pi.bus, "ovos.peers.house.pair").data["code"]})
    settle(pi, tab)
    lender, borrower = ask(pi.bus, "ovos.peers.get").data, ask(tab.bus, "ovos.peers.get").data
    rows = {**lender["devices"][0], **lender["offers"][0], **lender["permits"][0], **borrower["borrowed"][0]}
    texts = TEXT + (PKG / "locale/en-US/controlpanel.json").read_text()
    for field in re.findall(r"\{(\w+)[@}:]", texts) + re.findall(r'"(?:when|items|key|by)": "!?(\w+)"', TEXT):
        assert field in lender or field in rows, field
    assert borrower["borrowed"][0]["offer"] == "ovos_home" and borrower["borrowed"][0]["state"] == "online"
    assert lender["permits"][0]["access"] == "control"


def test_the_page_buttons_do_what_they_say(make, storage):  # noqa: F811
    pi = make("Pi", "a-pi", {"offer": ["ovos.home"]})
    tab = make("Tablet", "b-tab")
    tab._has_locally = pi._has_locally = lambda ns: False
    FakeHome(pi.bus)
    ask(pi.bus, "ovos.peers.house.setup", storage)
    ask(tab.bus, "ovos.peers.house.join", {"code": ask(pi.bus, "ovos.peers.house.pair").data["code"]})
    settle(pi, tab)
    assert ask(tab.bus, "ovos.peers.test").data == {"ok": True}
    status = ask(pi.bus, "ovos.peers.permit", {"permit": "b-tab/ovos.home", "groups": ["read"]}).data
    assert status["permits"][0]["access"] == "read"
    status = ask(tab.bus, "ovos.peers.borrow.update", {"ns": "ovos.home", "borrow": False}).data
    assert status["borrowed"][0]["state"] == "off" and status["borrowing"] == {}
    assert ask(tab.bus, "ovos.peers.test").data["error"] == "peers.err.nothing_borrowed"
    status = ask(pi.bus, "ovos.peers.offer.update", {"ns": "ovos.home", "offer": False}).data
    assert status["offers"][0]["lent"] is False


def test_the_form_never_shows_a_token(make):  # noqa: F811
    d = make("d", "a-d")
    d.state["house"] = {"secret": "x", "storage": {"type": "github", "repo": "anna/x", "token": "github_pat_secret"}}
    form = ask(d.bus, "ovos.peers.form").data
    assert form == {"type": "github", "repo": "anna/x", "joined": True}


def test_join_and_start_are_only_shown_outside_a_house(make):  # noqa: F811
    forms = [b for b in PAGE["blocks"] if b["type"] == "form" and b.get("show")]
    assert {b["save"]["send"] for b in forms} == {"ovos.peers.house.join", "ovos.peers.house.setup"}
    assert all(b["show"] == "!joined" for b in forms)
    assert ask(make("d", "a-d").bus, "ovos.peers.form").data["joined"] is False


def test_the_simple_part_on_top():
    top = [b for b in PAGE["blocks"] if not b.get("advanced")]
    assert [b["type"] for b in top] == ["text", "status", "form", "list"]
    assert PAGE["group"] == "everyday"
