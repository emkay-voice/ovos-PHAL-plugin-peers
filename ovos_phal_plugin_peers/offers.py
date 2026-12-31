"""What a device can lend: offers, the presets we know, and what never crosses.

An offer is one namespace of bus messages another device may use here:

    {"ns": "ovos.home", "title": "The home",
     "requests": {"read": [...], "control": [...], "admin": [...]},
     "events": [...]}

A request is answered on ``<request>.response``, unless the offer names
another answer type for it in ``answers`` (``ovos.persona.query`` is answered
on ``ovos.persona.answer``). ``timeout`` is how long a request may take, in
seconds (a large model thinks longer than a lamp turns off), and ``opt_in``
says a device borrows the offer only when it is turned on there.
``alongside`` says it is borrowed even by a device that has the namespace
itself - then only for requests marked ``context.peers_borrow`` (its own
calendar and the family's, answered as one; SPEC.md 2.3).

Every message type in an offer must be inside its own namespace, and none of
NEVER may be in it, whatever the configuration says.
"""
import fnmatch

from ovos_utils.log import LOG

GROUPS = ("read", "control", "admin")

#: never forwarded, whatever an offer says: what was heard and said, audio,
#: the device's own configuration, installing, and peers' and sync's business
NEVER = ("recognizer_loop:*", "speak", "speak:*", "mycroft.audio.*", "ovos.audio.*",
         "ovos.common_play.*", "ovos.utterance.*", "ovos.intent.*", "intent.*", "intent_failure",
         "mycroft.skills.*", "ovos.skills.*", "ovos.pip.*", "configuration.*", "mycroft.mic.*",
         "ovos.mic.*", "mycroft.stop", "stop", "ovos.sync.*", "ovos.peers.*",
         # the other name of each one above (ovos-spec-tools' MIGRATION_MAP): never under either
         "ovos.listener.*", "ovos.stop", "ovos.fallback.*", "mycroft.awoken", "complete_intent_failure",
         "detach_intent", "mycroft.skill.enable_intent", "mycroft.skill.disable_intent")

PRESETS = {
    # the home contract, emkay-voice/ovos-PHAL-plugin-home SPEC.md part 2
    "ovos.home": {
        "ns": "ovos.home",
        "title": "The home",
        "plugin": "ovos-PHAL-plugin-home",
        "requests": {
            "read": ["ovos.home.get", "ovos.home.find", "ovos.home.device.get", "ovos.home.room.get"],
            "control": ["ovos.home.set", "ovos.home.scene.activate"],
            "admin": ["ovos.home.brands.get", "ovos.home.brand.discover", "ovos.home.brand.pair",
                      "ovos.home.brand.unpair", "ovos.home.room.update", "ovos.home.device.update",
                      "ovos.home.site.update", "ovos.home.announce.update"],
        },
        # pairing progress is an event too, but only for whoever may pair
        "events": ["ovos.home.changed", "ovos.home.updated", "ovos.home.event"],
        "groups": ["read", "control"],
    },
    # the house's model, asked only when an Emkay gives up (docs/LENDING.md part 4):
    # OVOS-PERSONA-1 §8.5/§8.7, stateless and outside the house's pipeline. The
    # text of what was asked crosses, so nobody borrows it unless turned on
    "ovos.persona": {
        "ns": "ovos.persona",
        "title": "The house's assistant",
        "plugin": "ovos-persona",
        "requests": {"read": ["ovos.persona.query", "ovos.persona.list"]},
        "answers": {"ovos.persona.query": "ovos.persona.answer"},
        "events": [],
        "groups": ["read"],
        "timeout": 30,
        "opt_in": True,
    },
    # a search of the house's media, docs/LENDING.md part 3: answered by
    # ovos-PHAL-plugin-media-lender from the house's MediaProviders, each result
    # at an https address of the house's that the borrower plays itself
    "ovos.media": {
        "ns": "ovos.media",
        "title": "The house's music",
        "plugin": "ovos-PHAL-plugin-media-lender",
        "requests": {"read": ["ovos.media.search", "ovos.media.featured"]},
        "events": [],
        "groups": ["read"],
        "timeout": 6,
    },
    # the house's speakers, emkay-voice/ovos-PHAL-plugin-media-output: "play it
    # in the living room" on a Chromecast, a Snapcast group, a Home Assistant
    # player. Its plugins and their settings are the house's own: no admin group
    "ovos.media.output": {
        "ns": "ovos.media.output",
        "title": "The house's speakers",
        "plugin": "ovos-PHAL-plugin-media-output",
        "requests": {
            "read": ["ovos.media.output.get", "ovos.media.output.state", "ovos.media.output.channels",
                     "ovos.media.output.library"],
            "control": ["ovos.media.output.play", "ovos.media.output.pause", "ovos.media.output.resume",
                        "ovos.media.output.stop", "ovos.media.output.volume",
                        "ovos.media.output.power", "ovos.media.output.source"],
        },
        "events": ["ovos.media.output.changed"],
        "groups": ["read", "control"],
        "timeout": 12,
    },
    # the household's calendars and lists, emkay-voice/ovos-PHAL-plugin-calendar
    # SPEC.md part 3 (docs/LENDING.md part 5). Its sources and their secrets
    # are the house's own: no admin group, and the panel's messages are never in it
    "ovos.calendar": {
        "ns": "ovos.calendar",
        "title": "The calendar",
        "plugin": "ovos-PHAL-plugin-calendar",
        "requests": {
            "read": ["ovos.calendar.calendars.get", "ovos.calendar.events.get"],
            "control": ["ovos.calendar.event.add", "ovos.calendar.event.update", "ovos.calendar.event.remove",
                        "ovos.calendar.calendar.add", "ovos.calendar.calendar.update",
                        "ovos.calendar.calendar.remove"],
        },
        "events": ["ovos.calendar.changed"],
        "groups": ["read", "control"],
        "alongside": True,
    },
    "ovos.lists": {
        "ns": "ovos.lists",
        "title": "The lists",
        "plugin": "ovos-PHAL-plugin-calendar",
        "requests": {
            "read": ["ovos.lists.get", "ovos.lists.items.get"],
            "control": ["ovos.lists.item.add", "ovos.lists.item.update", "ovos.lists.item.remove",
                        "ovos.lists.add", "ovos.lists.remove"],
        },
        "events": ["ovos.lists.changed"],
        "groups": ["read", "control"],
        "alongside": True,
    },
    # who is home and the internet, emkay-voice/ovos-PHAL-plugin-network-scanner
    # SPEC.md (docs/LENDING.md part 5.1): only the house can look at its network.
    # Asking only - following a device is done on the house's control panel, and
    # the panel's messages are never in it. A scan takes some seconds.
    "ovos.netscan": {
        "ns": "ovos.netscan",
        "title": "Who is home",
        "plugin": "ovos-PHAL-plugin-network-scanner",
        "requests": {"read": ["ovos.netscan.presence.get", "ovos.netscan.internet.get",
                              "ovos.netscan.devices.get", "ovos.netscan.scan"]},
        "events": ["ovos.netscan.device.new"],
        "groups": ["read"],
        "timeout": 40,
    },
    # ... and what it tells: someone came home or left, the internet went or
    # came back. Their own namespaces (general on purpose: any presence source
    # may send them), so offers of their own - events only, borrowed with
    # ovos.netscan. A device that has the scanner itself borrows neither: the
    # probe asks the scanner, as these have no requests of their own
    "ovos.presence": {
        "ns": "ovos.presence",
        "title": "Who comes and goes",
        "plugin": "ovos-PHAL-plugin-network-scanner",
        "requests": {},
        "events": ["ovos.presence.arrived", "ovos.presence.left"],
        "groups": ["read"],
        "probe": "ovos.netscan.presence.get",
    },
    "ovos.internet": {
        "ns": "ovos.internet",
        "title": "The internet",
        "plugin": "ovos-PHAL-plugin-network-scanner",
        "requests": {},
        "events": ["ovos.internet.lost", "ovos.internet.back"],
        "groups": ["read"],
        "probe": "ovos.netscan.internet.get",
    },
    # picture instructions (LEGO, IKEA), emkay-voice/ovos-skill-build-buddy
    # house.py: a web page may not read the makers' sites, the house can. The
    # Emkay keeps its build and its place in it; the house only finds the
    # instructions and draws the pages, sent in parts a data channel takes.
    # The skill answers only where it can, so in a browser this is borrowed
    "ovos.build_buddy": {
        "ns": "ovos.build_buddy",
        "title": "Building instructions",
        "plugin": "ovos-skill-build-buddy.emkay-voice",
        "requests": {"read": ["ovos.build_buddy.source.find", "ovos.build_buddy.source.open",
                              "ovos.build_buddy.source.page"]},
        "events": [],
        "groups": ["read"],
        "timeout": 90,
    },
    # what is on the radio, emkay-voice/ovos-skill-radio: a web page may not read
    # the broadcasters' guides, the house can. Stations and programmes only, a few
    # stations at a time. The skill answers only outside a browser, so there this
    # is borrowed. The first question may have to read a week from the source
    "ovos.radio.guide": {
        "ns": "ovos.radio.guide",
        "title": "The radio guide",
        "plugin": "ovos-skill-radio.emkay-voice",
        "requests": {"read": ["ovos.radio.guide.stations", "ovos.radio.guide.programmes"]},
        "events": [],
        "groups": ["read"],
        "timeout": 60,
    },
    "ovos.tv.guide": {
        "ns": "ovos.tv.guide",
        "title": "The television's channels and guide",
        "plugin": "ovos-skill-tv.emkay-voice",
        "requests": {"read": ["ovos.tv.guide.channels", "ovos.tv.guide.programmes", "ovos.tv.guide.listed"]},
        "events": [],
        "groups": ["read"],
        "timeout": 60,
    },
    # who uses the house, emkay-voice/ovos-people-plugin: so "it's Emma now" is
    # understood on a device that thinks for itself too. It gets the names, and
    # only says who is at itself, and has the house judge three pictures tapped
    # there, or asks it to remember somebody new; the house keeps the list, and only the house
    # changes it. A namespace of its own: the device has the plugin as well
    "ovos.people.house": {
        "ns": "ovos.people.house",
        "title": "The people of the house",
        "plugin": "ovos-people-plugin",
        "requests": {"read": ["ovos.people.house.get"], "control": ["ovos.people.house.here.set", "ovos.people.house.confirm", "ovos.people.house.add"]},
        "events": ["ovos.people.house.changed"],
        "groups": ["read", "control"],
    },
    # spoken messages between the devices, emkay-voice/ovos-skill-intercom
    # (SPEC.md 2.4): addressed - sent to a named device, a room or everyone,
    # not lent by one. Offered by every device where the intercom answers
    # (the probe), and only text crosses: the skill on the receiving device
    # says it itself, it is never an utterance to handle
    "ovos.intercom": {
        "ns": "ovos.intercom",
        "title": "Messages between the devices",
        "plugin": "ovos-skill-intercom.emkay-voice",
        "requests": {"control": ["ovos.intercom.message"]},
        "events": [],
        "groups": ["read", "control"],
        "addressed": True,
        "probe": "ovos.intercom.ping",
    },
}


def never(msg_type: str) -> bool:
    return any(fnmatch.fnmatchcase(msg_type, p) for p in NEVER)


def _inside(ns: str, msg_type: str) -> bool:
    return msg_type.startswith(ns + ".")


def clean(offer) -> dict:
    """The offer as peers uses it, or None. Message types outside the
    namespace, or on the NEVER list, are left out and logged."""
    if isinstance(offer, str):
        offer = PRESETS.get(offer)
    if not isinstance(offer, dict) or not isinstance(offer.get("ns"), str) or not offer["ns"]:
        return None
    ns = offer["ns"].strip(".")
    if any(never(t) for t in (ns, ns + ".x", ns + ":x")):
        LOG.warning(f"ovos-PHAL-plugin-peers: {ns} can never be offered")
        return None

    def ok(t):
        if not isinstance(t, str) or not _inside(ns, t) or never(t):
            LOG.warning(f"ovos-PHAL-plugin-peers: {t!r} left out of the offer {ns}")
            return False
        return True

    requests = {g: [t for t in (offer.get("requests") or {}).get(g, []) if ok(t)] for g in GROUPS}
    asked = {t for g in GROUPS for t in requests[g]}
    answers = {}
    for t, a in (offer.get("answers") or {}).items():
        if t in asked and ok(a) and a not in asked:
            answers[t] = a
    groups = [g for g in (offer.get("groups") or ["read", "control"]) if g in GROUPS]
    try:
        timeout = min(max(float(offer.get("timeout") or 0), 0.0), 120.0) or None
    except (TypeError, ValueError):
        timeout = None
    return {"ns": ns, "title": str(offer.get("title") or ns), "plugin": offer.get("plugin") or "",
            "requests": requests, "answers": answers,
            "events": [t for t in offer.get("events") or [] if ok(t)],
            "groups": groups, "timeout": timeout, "opt_in": bool(offer.get("opt_in")),
            "alongside": bool(offer.get("alongside")),
            "addressed": bool(offer.get("addressed")),
            # addressed, but this device only sends: never told to the others
            "send_only": bool(offer.get("send_only")),
            # asked on this device only, never sent anywhere: is it answered here?
            "probe": offer.get("probe") if isinstance(offer.get("probe"), str) else None}


def shared(offers) -> list:
    """What other devices are told about this device's offers: all but the
    addressed ones it only sends with (it takes no messages itself)."""
    return [public(o) for o in offers if not o.get("send_only")]


def public(offer: dict) -> dict:
    """What other devices are told about an offer."""
    return {k: offer.get(k) for k in ("ns", "title", "requests", "answers", "events", "timeout", "opt_in",
                                      "alongside", "addressed")}


def answer_type(offer: dict, msg_type: str) -> str:
    """The type a request is answered on: ``<request>.response``, or what
    the offer names for it in ``answers``."""
    return ((offer or {}).get("answers") or {}).get(msg_type) or msg_type + ".response"


def group_of(offer: dict, msg_type: str):
    for g in GROUPS:
        if msg_type in offer["requests"].get(g, []):
            return g
    return None


def request_types(offer: dict) -> list:
    return [t for g in GROUPS for t in offer["requests"].get(g, [])]


def ns_of(msg_type: str, offers) -> str:
    """The namespace among ``offers`` a message type belongs to, or None."""
    best = None
    for ns in offers:
        if _inside(ns, msg_type) and (best is None or len(ns) > len(best)):
            best = ns
    return best
