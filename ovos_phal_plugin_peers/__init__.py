"""ovos-PHAL-plugin-peers: devices that each think for themselves, but borrow
from each other what they can't do themselves.

The Emkay on the bedroom tablet runs in a browser and can't reach the IKEA
hub; the Raspberry Pi by the router can. The Pi *offers* the home, the tablet
*borrows* it, and "turn off the light in the living room" works on the
tablet - with only the command and its answer crossing. What is heard and
said never leaves a device. See SPEC.md.

Two kinds of group, and a device can be in one of each:

- **My devices**: the group of ovos-PHAL-plugin-sync ("My Emkay"), one
  person's devices. Peers reads it from sync; nothing to set up here.
- **The house**: everybody's devices in one home, sharing only offers. Its
  own secret and storage, set up and joined here.

On the bus (answers are ``<type>.response``); all of it is this device's own
business and never forwarded:

    ovos.peers.get              {} -> devices, what this device offers and borrows
    ovos.peers.changed          (sent) a device came, went, or lends something else
    ovos.peers.offer.update     {"ns", "offer": bool, "groups"?}  what this device lends
    ovos.peers.borrow.update    {"ns", "borrow": bool, "from"?}   what it borrows, from whom
    ovos.peers.permit           {"device", "ns", "groups"}        what a device in the house may do here
    ovos.peers.house.setup      {"type", ...storage}              start the house here
    ovos.peers.house.pair       {"host"?} -> {"code"}   the code another device joins the house with
                                (a QR). A device that serves its own way in can
                                answer this itself with a link instead (Emkay Home
                                does: the code is then an http(s) address, and the
                                panel offers it as a link too - for a PC with no camera)
    ovos.peers.house.join       {"code", "name"?}  (name: what the house calls this device;
                                the code may also be the pairing link a house serves,
                                http(s)://<house>/#t=… - pasted on a PC with no camera)
    ovos.peers.house.leave      {}
    ovos.peers.probe            {}  look again at once at what answers here (a skill
                                that answers an addressed offer, just started, or
                                stopped or started taking messages: its probe answer
                                {"receive": false} makes the offer send-only)
    ovos.peers.sent             (sent) the end of an addressed send: {"id", "delivered",
                                "unreachable", "refused"} (SPEC.md 2.4)

Configuration, in mycroft.conf under PHAL.ovos-PHAL-plugin-peers:

    offer           []: presets ("ovos.home") or names of custom_offers this device lends.
                    An addressed preset (ovos.intercom) is offered by itself when
                    something here answers it, unless turned off here
    room            "": the room this device stands in ("kitchen"), so a
                    message can be sent there by the room's name
    offer_groups    {ns: ["read", "control"]}: what the others may do with it
    custom_offers   [{"ns", "title", "requests": {group: [types]}, "events": [types],
                      "answers"?: {request: answer type}, "timeout"?: s, "opt_in"?: bool}]
    borrow          {ns: {"enabled": true, "from": device id or null}}
    interval        30: seconds between looks at the groups' storage
    timeout         5: seconds a request may take on the lending device

What is changed with the messages above is kept in this device's own state
and wins over mycroft.conf.
"""
import base64
import json
import sys
import threading
import time
import uuid
from importlib import metadata
from pathlib import Path

from ovos_bus_client.message import Message
from ovos_plugin_manager.templates.phal import PHALPlugin, PHALValidator
from ovos_utils.log import LOG
from ovos_phal_plugin_sync import crypto
from ovos_phal_plugin_sync.backends import BackendError, known as known_backends, make as make_backend

from ovos_phal_plugin_peers import offers as O
from ovos_phal_plugin_peers.exchange import Exchange
from ovos_phal_plugin_peers.rendezvous import Rendezvous, peers_secret

NAME = "ovos-PHAL-plugin-peers"
CODE_PREFIX = "OVOS-PEERS-HOUSE-1:"
DEFAULTS = {"enabled": True, "offer": [], "offer_groups": {}, "custom_offers": [], "borrow": {},
            "interval": 30, "timeout": 5, "room": ""}
#: seconds between looks while a connection is being set up
FAST = 2
#: how long a local plugin may take to answer the probe, and how often to ask again (s)
PROBE = 1.5
REPROBE = 300


def state_dir() -> Path:
    from ovos_utils.xdg_utils import xdg_state_home
    return Path(xdg_state_home()) / "ovos-peers"


def sync_state() -> Path:
    from ovos_utils.xdg_utils import xdg_state_home
    return Path(xdg_state_home()) / "ovos-sync" / "state.json"


def default_name() -> str:
    import platform
    node = (platform.node() or "").split(".")[0]
    return node[:40] if node and node not in ("localhost", "emscripten") else "This device"


class LinkUsed(Exception):
    """A pairing link that was used already, or has expired."""


class PeersValidator(PHALValidator):
    @staticmethod
    def validate(config=None):
        return (config or {}).get("enabled", True) is not False


class PeersPlugin(PHALPlugin):
    validator = PeersValidator

    def __init__(self, bus=None, config=None, state=None, sync_file=None, connector=None, auto=True):
        self._auto = auto                       # False in tests: no timers, look() by hand
        # a look may come before the connector is set below (the template's
        # thread): it then finds none, and connects at the next look
        self.connector = None
        # a browser (Emkay) lends only what answers in it (_offers)
        self._browser = sys.platform == "emscripten"
        self.dir = Path(state) if state else state_dir()
        self.sync_file = Path(sync_file) if sync_file else sync_state()
        self.lock = threading.RLock()
        self.stopping = threading.Event()
        self._timer = None
        self.state = self._load("state.json") or {}
        self._local = {}                        # ns -> answered here (probe)
        # before the exchange: its changes may start a look at once
        self.groups = {}                       # "mine"/"house" -> Rendezvous
        self._probed = -1e9
        mine = self._mine_state()
        # one id for the device in every group: sync's, so My Emkay and peers agree
        device = mine.get("device") or self.state.get("device") or uuid.uuid4().hex[:12]
        if self.state.get("device") != device:
            self.state["device"] = device
            self._save("state.json", self.state)
        if config is None:
            from ovos_config import Configuration
            config = Configuration().get("PHAL", {}).get(NAME, {})
        super().__init__(bus=bus, name=NAME, config=dict(DEFAULTS, **config))
        name = (mine.get("secret") and mine.get("name")) or self.state.get("name") or mine.get("name") or default_name()
        self.exchange = Exchange(self.bus, device, name,
                                 kind="browser" if sys.platform == "emscripten" else "ovos",
                                 offers=self._offers(), timeout=float(self.config["timeout"]),
                                 borrow=self._borrow, allowed=self._allowed,
                                 has_locally=self._has_locally, changed=self._changed,
                                 room=str(self.config.get("room") or "")[:40])
        if connector is None and auto:
            from ovos_phal_plugin_peers import webrtc
            connector = webrtc.make()
        self.connector = connector
        if connector is not None:
            connector.on_link = self.exchange.add_link
        self.handlers = [("ovos.peers.get", self.handle_get),
                         ("ovos.peers.offer.update", self.handle_offer),
                         ("ovos.peers.borrow.update", self.handle_borrow),
                         ("ovos.peers.permit", self.handle_permit),
                         ("ovos.peers.house.setup", self.handle_house_setup),
                         ("ovos.peers.house.pair", self.handle_house_pair),
                         ("ovos.peers.house.join", self.handle_house_join),
                         ("ovos.peers.house.leave", self.handle_house_leave),
                         ("ovos.peers.test", self.handle_test),
                         ("ovos.peers.form", self.handle_form),
                         ("ovos.peers.probe", self.handle_probe),
                         ("ovos.peers.reload", self.handle_reload)]
        for topic, handler in self.handlers:
            self.bus.on(topic, handler)

    def use_connector(self, connector):
        """Connect with this connector from now on. For a device whose
        connector can only be made after the plugin started: in Emkay, the
        browser page holds the WebRTC connections (a Web Worker has none)."""
        if self.connector is not None and self.connector is not connector:
            self.connector.close()
        self.connector = connector
        connector.on_link = self.exchange.add_link
        for r in self.groups.values():
            r.connector = connector

    # -- files of this device -------------------------------------------------

    def _load(self, name):
        try:
            return json.loads((self.dir / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _save(self, name, data):
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / f".{name}.tmp"
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.dir / name)
        try:
            (self.dir / name).chmod(0o600)      # it holds the house's secret
        except OSError:
            pass

    def _mine_state(self) -> dict:
        """My Emkay's group, as ovos-PHAL-plugin-sync keeps it on this device."""
        try:
            return json.loads(self.sync_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    # -- what is lent, borrowed and allowed -----------------------------------

    def _offers(self) -> dict:
        custom = {o.get("ns"): o for o in self.config.get("custom_offers") or [] if isinstance(o, dict)}
        names = list(self.config.get("offer") or [])
        # an addressed preset: offered where something here answers it - to
        # send only, when it answered that this device takes no messages
        names += [ns for ns, p in O.PRESETS.items() if p.get("addressed") and self._local.get(ns)
                  and ns not in names]
        for ns, on in (self.state.get("offer") or {}).items():
            if on and ns not in names:
                names.append(ns)
            elif not on and ns in names:
                names.remove(ns)
        groups = dict(self.config.get("offer_groups") or {}, **(self.state.get("offer_groups") or {}))
        result = {}
        for ns in names:
            offer = custom.get(ns) or O.PRESETS.get(ns)
            if (self._browser and ns not in custom and offer and not offer.get("addressed")
                    and not self._local.get(ns)):
                # A browser has no home, no network scanner, no speakers of the
                # house: a preset is lent from it only where something in it
                # answers (the probe). Lending what isn't there would also keep
                # it from borrowing the real one from the house.
                continue
            if offer and ns in groups:
                offer = dict(offer, groups=groups[ns])
            if offer and offer.get("addressed") and self._local.get(ns) == "send":
                offer = dict(offer, send_only=True)
            offer = O.clean(offer)
            if offer:
                result[offer["ns"]] = offer
        return result

    def _borrow(self, ns) -> dict:
        cfg = dict((self.config.get("borrow") or {}).get(ns) or {})
        cfg.update((self.state.get("borrow") or {}).get(ns) or {})
        return cfg

    def _allowed(self, device, offer) -> set:
        info = self.exchange.known.get(device)
        if not info:
            return set()
        if info.get("group") == "mine":
            return set(offer["groups"])
        permits = (self.state.get("permits") or {}).get(device) or {}
        if offer["ns"] in permits:
            return set(permits[offer["ns"]])
        return set(offer["groups"]) - {"admin"}           # the house never gets admin by default

    def _installed(self, ns) -> bool:
        """Is the plugin that answers ns installed (and not turned off) here?"""
        plugin = (O.PRESETS.get(ns) or {}).get("plugin")
        if not plugin:
            return False
        try:
            from ovos_config import Configuration
            if (Configuration().get("PHAL", {}).get(plugin) or {}).get("enabled") is False:
                return False
        except Exception:
            pass
        try:
            # a PHAL plugin, or a skill (the intercom answers an addressed offer)
            return any(ep.name == plugin for group in ("opm.phal", "opm.skill", "ovos.plugin.skill")
                       for ep in metadata.entry_points(group=group))
        except Exception:
            return False

    def _has_locally(self, ns) -> bool:
        """True when something here answers ns itself (a device running
        ovos-PHAL-plugin-home has its own home and borrows none). Installed is
        not enough - ovos-skill-home brings the home's package along, also to
        an Emkay in a browser, where it never runs - so it is asked (probe)."""
        return self._local.get(ns, False)

    def probe(self) -> bool:
        """Ask the bus, for each preset whose plugin is installed here, whether
        it answers locally: its first "read" request, marked as peers' own so
        peers never forwards it. True if what is here changed."""
        changed = addressed = False
        for ns, preset in O.PRESETS.items():
            if ns in self.exchange.offers and not preset.get("addressed") and not self._browser:
                continue                        # lent from here: here by definition
            here = False
            if self._installed(ns):
                # an offer with events only names a request of its plugin to ask
                ask = preset.get("probe") or (preset["requests"].get("read") or [None])[0]
                if ask:
                    answer = self.bus.wait_for_response(Message(ask, {}, {"peers": {"probe": True}}),
                                                        O.answer_type(preset, ask), timeout=PROBE)
                    here = answer is not None
                    # an addressed offer answered here, but no messages taken: send only
                    if here and preset.get("addressed") and (answer.data or {}).get("receive") is False:
                        here = "send"
            if self._local.get(ns) != here:
                self._local[ns] = here
                changed = True
                addressed = addressed or bool(preset.get("addressed"))
        if addressed or (changed and self._browser):
            # an addressed offer comes and goes with what answers it here -
            # in a browser every offer does (_offers)
            self.exchange.set_offers(self._offers())
        elif changed:
            self.exchange.recompute()
        return changed

    def _changed(self):
        self.bus.emit(Message("ovos.peers.changed", self.exchange.status()))

    # -- groups ----------------------------------------------------------------

    def _claim(self, device, group) -> bool:
        """A device in both groups is connected to through My devices."""
        if group == "house" and "mine" in self.groups:
            return self.exchange.known.get(device, {}).get("group") != "mine"
        return True

    def _rendezvous(self):
        """The groups this device is in now (My Emkay may be joined or left in
        sync at any time)."""
        wanted = {}
        mine = self._mine_state()
        if mine.get("secret") and mine.get("storage"):
            wanted["mine"] = (mine["secret"], mine["storage"])
        house = self.state.get("house") or {}
        if house.get("secret") and house.get("storage"):
            wanted["house"] = (house["secret"], house["storage"])
        for r in self.groups.values():
            # a group made before the connector was set (a look while the plugin was starting) gets it now
            if r.connector is not self.connector:
                r.connector = self.connector
        for group in list(self.groups):
            r = self.groups[group]
            if group not in wanted or (r.storage, r.secret) != (wanted[group][1], peers_secret(wanted[group][0])):
                del self.groups[group]
        for group, (secret, storage) in wanted.items():
            if group not in self.groups:
                try:
                    self.groups[group] = Rendezvous(group, secret, storage, self.exchange, self.connector,
                                                    online=max(4 * float(self.config["interval"]), 60),
                                                    claim=self._claim)
                except BackendError as e:
                    LOG.warning(f"{NAME}: the {group} group's storage: {e}")
        return self.groups

    def look(self) -> bool:
        """Look at every group once; True while a connection is being set up."""
        if time.monotonic() - self._probed > REPROBE:
            self._probed = time.monotonic()
            self.probe()
        busy = False
        for r in list(self._rendezvous().values()):
            busy = r.tick() or busy
        return busy

    def run(self):
        """The template starts this as a thread; it only plans the first look.
        The looks are timers, so it also runs where there are no threads
        (Emkay in a browser)."""
        if self._auto:
            self._plan(1)

    def _plan(self, seconds):
        if self.stopping.is_set():
            return
        if self._timer is not None:
            self._timer.cancel()
        self._timer = threading.Timer(seconds, self._look)
        self._timer.daemon = True
        self._timer.start()

    def _look(self):
        busy = False
        try:
            busy = self.look()
        except Exception as e:
            LOG.error(f"{NAME}: {e}")
        self._plan(FAST if busy else float(self.config["interval"]))

    def shutdown(self):
        self.stopping.set()
        if self._timer is not None:
            self._timer.cancel()
        self.exchange.close()
        if self.connector is not None:
            self.connector.close()
        super().shutdown()

    # -- the bus ---------------------------------------------------------------

    def _answer(self, message, data):
        self.bus.emit(message.response(data))

    def status(self) -> dict:
        """What ovos.peers.get answers: the exchange's view, plus rows the
        control panel's page shows (controlpanel.json)."""
        s = self.exchange.status()
        s["groups"] = {g: {"storage": self._describe(r), "problem": r.problem} for g, r in self.groups.items()}
        s["house"] = bool((self.state.get("house") or {}).get("secret"))
        s["mine"] = bool(self._mine_state().get("secret"))
        s["house_state"] = "yes" if s["house"] else "no"
        s["mine_state"] = "yes" if s["mine"] else "no"
        s["connects"] = self.connector is not None
        s["problem"] = next((r.problem for r in self.groups.values() if r.problem), "")
        for d in s["devices"]:
            d["state"] = "online" if d["online"] else "offline"
        s["offers"] = self._offer_rows()
        s["borrowed"] = self._borrow_rows()
        s["permits"] = self._permit_rows()
        return s

    @staticmethod
    def _label(ns) -> dict:
        """A preset's name is a label of the page (peers.offer.ovos_home); any
        other offer shows its own title."""
        if ns in O.PRESETS:
            return {"offer": ns.replace(".", "_"), "custom_title": ""}
        return {"offer": "", "custom_title": ns}

    @staticmethod
    def _access(groups) -> str:
        groups = set(groups or ())
        return next((g for g in ("admin", "control", "read") if g in groups), "none")

    def _offer_rows(self) -> list:
        lent = self.exchange.offers
        names = list(O.PRESETS) + [o.get("ns") for o in self.config.get("custom_offers") or []
                                    if isinstance(o, dict) and o.get("ns")]
        rows = []
        for ns in dict.fromkeys(names):
            row = {"ns": ns, "lent": ns in lent, "access": self._access(lent[ns]["groups"]) if ns in lent else "none"}
            rows.append(dict(row, **self._label(ns)))
        return rows

    def _borrow_rows(self) -> list:
        ex = self.exchange
        rows = {}
        for device, info in ex.known.items():
            for ns in info["offers"]:
                if ns in ex.offers or ns in rows:
                    continue
                lender = ex.borrowed.get(ns)
                on = lender is not None
                frm = lender if on else device
                rows[ns] = dict({"ns": ns, "enabled": on, "from_name": ex.known.get(frm, {}).get("name", frm),
                                 "state": ("online" if frm in ex.links else "offline") if on else "off"},
                                **self._label(ns))
        return list(rows.values())

    def _permit_rows(self) -> list:
        """For each device in the house that borrows from this one: what it may do."""
        ex = self.exchange
        rows = []
        for device, info in ex.known.items():
            if info.get("group") != "house":
                continue
            for ns, offer in ex.offers.items():
                if ns in ex.wants.get(device, ()) or ns in (self.state.get("permits") or {}).get(device, {}):
                    rows.append(dict({"permit": f"{device}/{ns}", "name": info["name"],
                                      "access": self._access(self._allowed(device, offer))}, **self._label(ns)))
        return rows

    @staticmethod
    def _describe(r):
        try:
            return r.backend.describe()
        except Exception:
            return r.storage.get("type", "")

    def handle_get(self, message):
        self._answer(message, self.status())

    def _set_state(self, key, ns, value):
        with self.lock:
            self.state.setdefault(key, {})[ns] = value
            self._save("state.json", self.state)

    def handle_offer(self, message):
        ns = message.data.get("ns", "")
        if ns not in O.PRESETS and ns not in {o.get("ns") for o in self.config.get("custom_offers") or []}:
            return self._answer(message, {"error": "peers.err.unknown_offer"})
        self._set_state("offer", ns, bool(message.data.get("offer", True)))
        if "groups" in message.data:
            self._set_state("offer_groups", ns, [g for g in message.data["groups"] if g in O.GROUPS])
        self.exchange.set_offers(self._offers())
        self._answer(message, self.status())

    def handle_borrow(self, message):
        ns = message.data.get("ns", "")
        self._set_state("borrow", ns, {"enabled": bool(message.data.get("borrow", True)),
                                       "from": message.data.get("from") or None})
        self.exchange.recompute()
        self._answer(message, self.status())

    def handle_permit(self, message):
        device, ns = message.data.get("device", ""), message.data.get("ns", "")
        if "permit" in message.data:                       # a row on the panel: "device/ns"
            device, _, ns = str(message.data["permit"]).partition("/")
        groups = [g for g in message.data.get("groups") or [] if g in O.GROUPS]
        with self.lock:
            self.state.setdefault("permits", {}).setdefault(device, {})[ns] = groups
            self._save("state.json", self.state)
        self._answer(message, self.status())

    def handle_test(self, message):
        """Ask every lender something harmless (the first thing it lets
        everyone ask) and say whether it answered."""
        ex = self.exchange
        if not ex.borrowed:
            return self._answer(message, {"error": "peers.err.nothing_borrowed"})
        failed = []
        for ns, lender in ex.borrowed.items():
            offer = ex.known.get(lender, {}).get("offers", {}).get(ns)
            reads = (offer or {}).get("requests", {}).get("read") or []
            if not reads:
                continue
            answer = self.bus.wait_for_response(Message(reads[0], {}), O.answer_type(offer, reads[0]),
                                                timeout=((offer or {}).get("timeout") or ex.timeout) + 1)
            data = answer.data if answer else {}
            if not answer or data.get("ok") is False:
                failed.append(ex.known.get(lender, {}).get("name", lender))
        if failed:
            return self._answer(message, {"error": "peers.err.test", "failed": failed})
        self._answer(message, {"ok": True})

    def handle_probe(self, message):
        """A skill that answers an addressed offer has started: look now, not
        in five minutes. In a thread - the probe waits on the bus."""
        def probe():
            try:
                self._probed = time.monotonic()
                self.probe()
            except Exception as e:  # noqa: BLE001
                LOG.error(f"{NAME}: probe: {e}")
        threading.Thread(target=probe, daemon=True).start()

    def handle_form(self, message):
        """What the house forms show: the house's storage, without its token
        or password - never the code."""
        storage = dict((self.state.get("house") or {}).get("storage") or {"type": "github"})
        for key in getattr(known_backends().get(storage.get("type")), "SECRET", ()):
            storage.pop(key, None)
        # the forms to join or start a house are only shown while not in one
        storage["joined"] = bool((self.state.get("house") or {}).get("secret"))
        self._answer(message, storage)

    def handle_reload(self, message):
        """The page saved this device's settings in mycroft.conf."""
        self.config = dict(DEFAULTS, **(message.data.get("config") or {}))
        self.exchange.timeout = float(self.config["timeout"])
        self.exchange.room = str(self.config.get("room") or "")[:40]
        self.exchange.set_offers(self._offers())
        self._answer(message, self.status())

    # -- the house -------------------------------------------------------------

    def _storage_from(self, data: dict) -> dict:
        cls = known_backends().get(data.get("type", ""))
        if cls is None:
            raise BackendError("unknown storage")
        return {"type": data["type"], **{k: str(data.get(k) or "").strip() for k in cls.FIELDS}}

    def _use_house(self, secret, storage):
        make_backend(storage, crypto.group_id(peers_secret(secret))).list()     # it answers
        with self.lock:
            self.state["house"] = {"secret": secret, "storage": storage}
            self._save("state.json", self.state)
        if self._auto:
            self._plan(0.1)

    def handle_house_setup(self, message):
        try:
            self._use_house(crypto.new_secret(), self._storage_from(message.data))
        except BackendError as e:
            return self._answer(message, {"error": "peers.err.storage", "detail": str(e)[:300]})
        self._answer(message, self.status())

    def house_code(self) -> str:
        house = self.state["house"]
        raw = json.dumps({"s": house["secret"], "st": house["storage"]}, separators=(",", ":"))
        return CODE_PREFIX + base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")

    def handle_house_pair(self, message):
        if not (self.state.get("house") or {}).get("secret"):
            return self._answer(message, {"error": "peers.err.no_house"})
        self._answer(message, {"code": self.house_code()})

    def handle_house_join(self, message):
        code = "".join((message.data.get("code") or "").split())
        name = str(message.data.get("name") or "").strip()[:40]
        if code.startswith(("http://", "https://")):
            # the pairing link a house serves (Emkay Home's "Add an Emkay"),
            # pasted here on a device with no camera: trade it for the code
            try:
                code, name = self._from_link(code, name)
            except LinkUsed:
                return self._answer(message, {"error": "peers.err.link"})
            except Exception as e:  # noqa: BLE001
                return self._answer(message, {"error": "peers.err.storage", "detail": str(e)[:300]})
        try:
            if not code.startswith(CODE_PREFIX):
                raise ValueError
            body = code[len(CODE_PREFIX):]
            raw = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
            self._use_house(raw["s"], raw["st"])
        except BackendError as e:
            return self._answer(message, {"error": "peers.err.storage", "detail": str(e)[:300]})
        except (ValueError, KeyError, TypeError):
            return self._answer(message, {"error": "peers.err.code"})
        mine = self._mine_state()
        if name and not (mine.get("secret") and mine.get("name")):
            # the name it was given where it joined (the house page): what the
            # house calls it - unless this device is in a My Emkay, named there
            self.rename(name)
        self._answer(message, self.status())

    @staticmethod
    def _from_link(link: str, name: str = "") -> tuple:
        """http(s)://<house>/#t=<one-time code> -> (the house's code, the name
        it gave this device). The house trades the one-time code once, at
        https://<house>/api/redeem, as its own pairing page does when "here
        on this device" is chosen."""
        import re
        from urllib.parse import parse_qs, urlparse
        import requests
        u = urlparse(link)
        found = re.search(r"(?:^|&)t=([\w-]+)", u.fragment or "")
        if not found or not u.hostname:
            raise ValueError("not a pairing link")
        r = requests.post(f"https://{u.hostname}/api/redeem", json={"code": found.group(1), "think": "here"},
                          timeout=20)
        if r.status_code == 410:
            raise LinkUsed()
        r.raise_for_status()
        frag = parse_qs(urlparse(r.json()["url"]).fragment)
        return frag["house"][0], name or (frag.get("name") or [""])[0]

    def rename(self, name: str):
        with self.lock:
            self.state["name"] = name
            self._save("state.json", self.state)
        self.exchange.name = name
        self.exchange.hello_all()

    def handle_house_leave(self, message):
        r = self.groups.pop("house", None)
        if r:
            r.leave()
        with self.lock:
            self.state.pop("house", None)
            self.state.pop("permits", None)
            self._save("state.json", self.state)
        for device, info in list(self.exchange.known.items()):
            if info.get("group") == "house":
                self.exchange.forget(device)
        self._answer(message, self.status())
