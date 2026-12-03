"""What a device can lend: offers, the presets we know, and what never crosses.

An offer is one namespace of bus messages another device may use here:

    {"ns": "ovos.home", "title": "The home",
     "requests": {"read": [...], "control": [...], "admin": [...]},
     "events": [...]}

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
         "ovos.mic.*", "mycroft.stop", "stop", "ovos.sync.*", "ovos.peers.*")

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
    groups = [g for g in (offer.get("groups") or ["read", "control"]) if g in GROUPS]
    return {"ns": ns, "title": str(offer.get("title") or ns), "plugin": offer.get("plugin") or "",
            "requests": requests, "events": [t for t in offer.get("events") or [] if ok(t)],
            "groups": groups}


def public(offer: dict) -> dict:
    """What other devices are told about an offer."""
    return {k: offer[k] for k in ("ns", "title", "requests", "events")}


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
