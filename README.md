# <img src='https://raw.githubusercontent.com/emkay-voice/ovos-PHAL-plugin-peers/main/icon.png' card_color='#000000' width='50' height='50' style='vertical-align:bottom'/> ovos-PHAL-plugin-peers

Several OpenVoiceOS devices that each **think for themselves**, but **borrow
from each other** what they can't do themselves – over the LAN only, between
devices that belong together.

> Forwarding, the house, My devices through
> [ovos-PHAL-plugin-sync](https://github.com/emkay-voice/ovos-PHAL-plugin-sync),
> WebRTC on a normal OVOS, Emkay in a browser (its own connector), messages
> sent to a named device, a room or everyone, and the control-panel page work
> and are tested. See [SPEC.md](https://github.com/emkay-voice/ovos-PHAL-plugin-peers/blob/main/SPEC.md) for the
> whole design and what is still open.

Made for [Emkay](https://github.com/emkay-voice/emkay) and
[Emkay Home](https://github.com/emkay-voice/emkay-home), and works with any
OpenVoiceOS: it is a plain PHAL plugin that talks on the bus.

## The idea

The Emkay on the bedroom tablet runs in a browser. It hears, understands and
answers by itself – but a browser can't reach the IKEA hub on the LAN. The
Raspberry Pi by the router can. With peers, the Pi **lends** the home, the
tablet **borrows** it, and *"turn off the light in the living room"* works on
the tablet.

- **Not a brain somewhere else.** Every device keeps its own listener, speech,
  intents, skills and voice. Only the command and its answer cross – what is
  heard and said never leaves the device. That is the difference from HiveMind.
- **Nothing changes for skills.** `ovos-skill-home` sends `ovos.home.set` and
  gets `ovos.home.set.response` as always; it doesn't know the home is on the Pi.
  The room the request was said in (`site_id`) comes along.
- **Only what is lent crosses.** A device lends namespaces of bus messages
  (`ovos.home`), grouped as *read*, *control* and *admin*. What is heard and
  said, audio, configuration and installing can never be lent.
- **The lender decides** what it lends and to whom.
- **On the LAN only.** WebRTC data channels, encrypted, with **no STUN server
  and no relay** – nobody outside the house learns that the devices meet.
  The devices exchange their connection offers through sealed files in the
  group's storage, so only the group can connect.
- **Guardian sees what crosses.** Every request to or from another device is
  sent as an `ovos.network.request` entry (`"kind": "peer"`, the device's name,
  the message type, ok or not – never the data), so Guardian's *"what just
  happened?"* can say which device was asked. What another device asked
  *this* one is marked `"direction": "in"`: it didn't go out from here.
- **When the lender is away**, peers answers for it (`peer_unavailable`, with
  the device's name), so the skill can say which device isn't answering.

## Sent, not lent: to a device, a room or everyone

Some things aren't lent by one device but **sent** to others: *"send a
message to the bedroom"*, *"say it in the kitchen"*, *"say it on all
devices"*. Such an offer is **addressed** – every device that has it both
sends and receives, and the request says who it is for:

```python
bus.emit(Message("ovos.intercom.message", {"text": "Dinner is ready"},
                 {"peers_to": "kitchen", "peers_send": "my-id"}))   # a name, a room, an id, "all", or a list
```

- Each receiving device answers (`ovos.intercom.message.response`, with
  `context.peers = {"from", "name", "send"}`), and peers ends with
  `ovos.peers.sent {"id", "delivered", "unreachable", "refused"}`.
- A name no device has is answered at once with `not_found`.
- Names are found inside what was said: *"the bedroom"* and *"soveværelset"*
  find the device called *Soveværelse*. The room is this device's `room`
  setting.
- **The receiver decides** who may send to it (`control`) – in the house, on
  its page, device by device.
- A device can **send only** – a Home with no speaker: its skill answers
  peers' probe with `{"receive": false}`, and the others never see it as a
  receiver, not even for "all".
- Only the offer's own request type crosses. It is text for the receiving
  skill to say itself – never `speak`, never an utterance to handle.

The `ovos.intercom` preset is the first: offered by itself wherever
[ovos-skill-intercom](https://github.com/emkay-voice/ovos-skill-intercom)
runs. Reminders and home alarms on every device come next. See SPEC.md 2.4.

## Two kinds of group

- **My devices** – the group from ovos-PHAL-plugin-sync ("My Emkay"): one
  person's devices. Nothing to set up here; peers uses sync's group.
- **The house** – everybody's devices in one home, sharing **only** what is
  lent. Its own secret and storage: the Pi lending the lights never holds
  anyone's My Emkay secret, and family members never see each other's.

A device can be in one of each, and looks in My devices first.

## On the bus

```
ovos.peers.get              {} -> devices, what this device lends and borrows
ovos.peers.changed          (sent) a device came, went, or lends something else
ovos.peers.offer.update     {"ns", "offer": bool, "groups"?}   what this device lends
ovos.peers.borrow.update    {"ns", "borrow": bool, "from"?}    what it borrows, and from whom
ovos.peers.permit           {"device", "ns", "groups"}         what a device in the house may do here
ovos.peers.house.setup      {"type", ...storage}               start the house here
ovos.peers.house.pair       {} -> {"code"}                     the code to join the house (show it as a QR)
ovos.peers.house.join       {"code"}
ovos.peers.house.leave      {}
ovos.peers.test             {} -> {"ok"} or an error: ask every lender something harmless
ovos.peers.form             {} -> the house's storage for the panel's forms, never a token
ovos.peers.probe            {}  look again now at what answers here (a skill just started)
ovos.peers.sent             (sent) the end of an addressed send
```

## The control panel page

**The house**, in the everyday part of the menu of
[ovos-control-panel](https://github.com/OpenVoiceOS/ovos-control-panel)
(`controlpanel.json`, in every Emkay language – the words are in
`tools/translations.py`). On top, what most people need: whether this device
is in the house, *Try it*, joining with a link or code (only while it isn't
in one), and the other devices. The rest is folded away under **Advanced**:
the QR code to add another device, what this device lends and what the others
may do with it, what it borrows, starting a house, and the settings. A panel
that doesn't know the fold yet shows it all as one page.

## Configuration

Emkay Home with the home lends it with `"offer": ["ovos.home"]`. A device
with `ovos-PHAL-plugin-home` installed has its own home and borrows none.

The house's secret is kept in the plugin's own state file
(`~/.local/state/ovos-peers/state.json`, readable only by the user), never in
mycroft.conf.

## Without the control panel

The settings are in `~/.config/mycroft/mycroft.conf`, under `PHAL` → `ovos-PHAL-plugin-peers`:

| Setting | Default | What it does |
|---|---|---|
| `offer` | `[]` | What this device lends: presets (`"ovos.home"`) or the `ns` of a custom offer |
| `offer_groups` | `"the preset's"` | What the others may do with it: `{"ovos.home": ["read", "control"]}` |
| `custom_offers` | `[]` | `{"ns", "title", "requests": {"read": [...], "control": [...]}, "events": [...]}` |
| `borrow` | `{}` | What it borrows, and from whom: `{"ovos.home": {"enabled": true, "from": null}}`. `{}`: all that is lent |
| `interval` | `30` | Seconds between looks at the groups' storage, 10–3600 (2 while connecting) |
| `timeout` | `5` | Seconds a request may take on the lending device, 1–60 |
| `room` | `""` | The room this device stands in (`"kitchen"`), so a message can be sent to the room |
| `enabled` | `true` | The plugin itself. `false` turns it off |

For example, a house that lends its lamps, standing in the hall:

```json
{
  "PHAL": {
    "ovos-PHAL-plugin-peers": {
      "offer": [
        "ovos.home"
      ],
      "room": "hall"
    }
  }
}
```

If `mycroft.conf` already has a `PHAL` part, put the plugin's part inside it. Restart OpenVoiceOS
afterwards.

## Install

```
pip install "ovos-PHAL-plugin-peers[webrtc]"     # a normal OVOS: connects with aiortc
pip install ovos-PHAL-plugin-peers               # Emkay in a browser brings its own connector
```

## Try it

```
pip install -e ".[webrtc,test]"
pytest tests      # includes two devices connecting over real WebRTC, meeting only through a folder
```

## Questions and ideas

Ask, share an idea or show what you made in [Emkay's discussions](https://github.com/orgs/emkay-voice/discussions) – reading needs no account. Something that doesn't work goes in this repo's [issues](https://github.com/emkay-voice/ovos-PHAL-plugin-peers/issues).

## License

Apache-2.0. Made by [emkay-voice](https://github.com/emkay-voice), maintained by Andreas Lorensen.
