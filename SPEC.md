# Peers – lending what a device can do – draft 0.2

> **Status: draft.** The implementation is this repo (0.2): forwarding, the house, My devices through sync, WebRTC with aiortc on a normal OVOS and Emkay's own connector in a browser, and addressed offers (2.4). Working name: *peers* (`ovos-PHAL-plugin-peers`, messages `ovos.peers.*`) – the name is open (part 8). Names, messages and fields can still change.

Several OpenVoiceOS devices that each **think for themselves**, but can **borrow from each other** what they can't do themselves.

The Emkay on the bedroom tablet runs in a browser. It hears, understands and answers by itself – but a browser can't reach the IKEA hub on the LAN. The Raspberry Pi by the router can. With peers, the Pi *offers* the home, the tablet *borrows* it, and "turn off the light in the living room" works on the tablet. Only one small message crosses: the command and its answer. What was said and heard never leaves the tablet.

```
 bedroom tablet (Emkay, browser)                     Pi by the router (OVOS)
 ┌───────────────────────────────┐                  ┌───────────────────────────────┐
 │ listener → STT → intents      │                  │                               │
 │ ovos-skill-home               │                  │ ovos-PHAL-plugin-home         │
 │   emits ovos.home.set ──┐     │                  │   + ovos-home-plugin-dirigera │
 │                         ▼     │   ovos.home.set  │                ▲              │
 │ ovos-PHAL-plugin-peers ═══════╪══════════════════╪═► ovos-PHAL-plugin-peers      │
 │   (borrows ovos.home.*) ◄═════╪══════════════════╪══ .response, events          │
 │ TTS: "the light is off"       │                  │                               │
 └───────────────────────────────┘                  └───────────────────────────────┘
```

## 1. What it is – and isn't

- **Not a brain somewhere else.** That is HiveMind (a satellite sends what it hears to a master that thinks for it) and Emkay Home in "brain" mode. Peers is the opposite: every device keeps its own listener, STT, intents, skills and TTS. A device that borrows nothing works exactly as before.
- **Not the whole bus.** Only the message namespaces a device *offers* cross, and only to devices in the group. Utterances, audio, what was heard and said, and configuration never do (part 5).
- **Not sync.** [ovos-PHAL-plugin-sync](https://github.com/emkay-voice/ovos-PHAL-plugin-sync) ("My Emkay") shares *state* through a storage – settings, the library, the coach's workouts – and works with devices that are rarely online at the same time. Peers shares *actions*, live, between devices that are online now. They use the same group (part 4.1), so a device is added once.
- **A layer under the contracts, not part of one.** The home is the first use, but the same works for MIDI, announcements and a browser's sensors (part 7). The home contract needs no change: `ovos.home.*` simply reaches a manager that runs on another device.

## 2. The model

### 2.1 Devices

Every device in the group has an id (the sync device id), a name the user gave it ("Bedroom tablet", "Pi by the router") and a kind: `browser` (Emkay in Pyodide) or `ovos` (a normal OVOS install, Emkay Home included).

### 2.2 Offers

An **offer** is a namespace a device lets the others use:

```json
{
  "ns": "ovos.home",
  "title": "The home",
  "requests": {
    "read":    ["ovos.home.get", "ovos.home.find", "ovos.home.device.get", "ovos.home.room.get"],
    "control": ["ovos.home.set", "ovos.home.scene.activate"]
  },
  "events": ["ovos.home.changed", "ovos.home.updated", "ovos.home.event"]
}
```

- **`requests`** are message types a borrower may send, grouped by what they allow. The groups are the home contract's own (2.6): `read`, `control`, `admin`. Each request is answered with `<type>.response` – or the type named for it in **`answers`** (`{"ovos.persona.query": "ovos.persona.answer"}`), for OVOS contracts that answer otherwise. An offer may also give a **`timeout`** (seconds) and be **`opt_in`** (borrowed only when turned on). See [docs/LENDING.md](docs/LENDING.md) part 2.
- **`events`** are message types the offering device sends on to everyone who borrows the offer.
- **`admin` is never offered by default.** Pairing a hub, renaming rooms and the like are done on the device itself, in its control panel.
- **Presets** in the plugin cover the contracts we know (`ovos.home` first). Anything else is written in mycroft.conf (part 6). Later a plugin may ship its own offer (part 8).

### 2.3 Borrowing

- A device **borrows an offer automatically** when a device in the group offers it, and it doesn't have the same namespace itself (a device with `ovos-PHAL-plugin-home` installed answers `ovos.home.*` locally and borrows nothing for it).
- **One lender per namespace.** If two devices offer the same, the user picks one on the panel page; until then, the first one that answers. Merging two homes into one is not peers' job – later, the home manager can have a peer brand (part 8).
- The user can turn borrowing off for any offer on a device ("the guest room tablet doesn't control the house").
- **Alongside** *(the calendar and lists presets, [ovos-PHAL-plugin-calendar's SPEC.md](https://github.com/emkay-voice/ovos-PHAL-plugin-calendar/blob/main/SPEC.md) part 4)*. Some things a device has itself *and* wants the house's too: its own calendar and the family's, answered as one. An offer marked `"alongside": true` is borrowed even when the device has the namespace itself, but then peers forwards **only the requests that ask for it** – those with `context.peers_borrow: true` (not inside `context.peers`, which marks what came from a peer and is never sent on), sent by the device's own manager when it asks the house as one of its sources. Everything else on the device stays local, and the local manager never answers a request so marked (it is for the lender). The answer comes back as always, with `context.peers.from`. The answer to a marked request is put on `<answer type>.borrowed` (`ovos.calendar.events.get.response.borrowed`), so a skill waiting for the device's own answer never takes the lender's. A marked request for a namespace nothing here borrows is answered at once by peers with `not_borrowed`, so the asker never waits for a lender that isn't there. `ovos.peers.get` lists what is borrowed alongside (`alongside`). (The persona needed no such mark – a device's ovos-persona answers what isn't its own with nothing, and the asker takes only the lender's answer; LENDING.md part 4.)

### 2.4 Addressed: to a named device, a room or everyone

Lending has one lender per namespace. Some things are not lent but **sent**: a spoken message from the living room to the bedroom ([ovos-skill-intercom](https://github.com/emkay-voice/ovos-skill-intercom)), "say it in the kitchen", a reminder or a home alarm on every device ([emkay-home#50](https://github.com/emkay-voice/emkay-home/issues/50)). Here every device is both sender and receiver, so it is an offer of its own kind:

```json
{
  "ns": "ovos.intercom",
  "title": "Messages between the devices",
  "addressed": true,
  "requests": {"control": ["ovos.intercom.message"]},
  "events": []
}
```

- **`addressed: true`** – every device that has the offer both offers and borrows it; the one-lender rule (2.3) doesn't apply. A device without it neither sends nor receives.
- **Who has it.** An addressed preset is offered by itself on a device where something answers it – the probe (`ovos.intercom.ping` for the intercom), asked again at once when the skill sends `ovos.peers.probe` as it starts. It can be turned off on the panel like any offer, and a custom offer can be addressed too.
- **Send only.** A device can send without taking messages itself – a Home with no speaker. Its skill answers the probe with `{"receive": false}`, and the offer is `send_only` there: other devices are never told of it (hello, peers file), so it is no target, not even for `"all"`, and a request that reaches it anyway is refused (`not_offered`). It still sends.
- **Who it's for** is in `context.peers_to`: a device id, a device's name ("bedroom"), a room, `"all"`, or a list of these. A device's room is the `room` setting (part 6), sent along in its hello and its peers file. Names and rooms are matched without case; a name said inside a longer phrase ("the bedroom", *"soveværelset"* for a device called *Soveværelse*) is found too – the device's name in what was said, never the reverse, the longest such name winning. A device is never sent its own message. A name matching no device is answered at once by peers with `not_found`, so the skill can say *"I don't know a bedroom"*.
- **The answer** comes back from each receiver as always (`<type>.response`), one per device, with `context.peers = {"from", "name", "send"}`. A receiver that is away or doesn't answer in time is answered for by peers (`peer_unavailable`, `peer_timeout`), named the same way. Peers ends every send with `ovos.peers.sent`:

  ```json
  {"id": "…", "delivered": [{"id", "name"}], "unreachable": [{"id", "name"}], "refused": [{"id", "name"}]}
  ```

  `refused`: the receiver doesn't let this device send there (`not_allowed`), or its skill answered `"ok": false`. `unreachable`: away, too slow, or it no longer has the offer. The sender may choose the id with `context.peers_send`; each answer carries it as `context.peers.send`, so a skill waits for its own `ovos.peers.sent`. For a name matching nothing, `ovos.peers.sent` comes at once with `"error": "not_found"`.
- **On the receiving device** the request arrives with `context.peers = {"from", "name", "request"}` – `name` is what this device calls the sender. `context.peers_to` and `context.peers_send` are taken off. A request without `context.peers` is the device's own, being sent: the receiving skill leaves it alone.
- **Still never `speak`.** The message type is the skill's own; the skill on the receiving device decides to say it. A message is text to be spoken, never an utterance to be handled (part 5) – the intercom's boundary: it speaks messages, it never executes commands.
- **Who may send** is set on the receiver like any offer (part 5): `control` may send here, `read` may not. In My devices everything is allowed; in the house the receiver's page lists each device that may send to it (its hello says so), with *may control* / *may only ask* / *nothing*. The house may let the guest room tablet receive the house's announcements but not send to the bedroom.

## 3. On the bus

### 3.1 Forwarding

Nothing changes for skills. `ovos-skill-home` sends `ovos.home.set` and waits for `ovos.home.set.response` as always. On the borrowing device, peers picks up the request, sends it to the lender and puts the answer back on the local bus.

On the lending device, peers puts the request on its own bus with the original `context`, plus:

```json
"context": {
  "session": {"session_id": "…", "site_id": "bedroom-tablet"},
  "peers": {"from": "<device id>", "request": "<request id>"}
}
```

- **`site_id` is kept**, so the home manager knows which room the request came from – "turn off the light" said in the bedroom means the bedroom.
- **The answer is found by `context.peers.request`.** OVOS' `message.response()` and `message.reply()` copy the context, so it comes back with the answer. **An offered namespace must answer with `message.response()`** (the home manager does) – an answer built as a new `Message` can't be matched and times out.
- **No loops:** a message that has `context.peers.from` is never forwarded again.

### 3.2 When it can't be reached

If the lender is offline, doesn't answer within the request's timeout, or the device isn't allowed, peers answers the request itself:

```json
// ovos.home.set.response
{"ok": false, "error": {"code": "peer_unavailable", "message": "…", "peer": "Pi by the router"}}
```

Codes: `peer_unavailable`, `peer_timeout`, `not_allowed`. The shape is the home contract's own, so the home skill can say *"the Pi by the router isn't answering – it handles the lights"*. Contracts without `ok`/`error` get the same fields in their response data.

### 3.3 Peers' own messages

| Message | Data | Response / what |
|---|---|---|
| `ovos.peers.get` | – | `{devices: [{id, name, kind, group, online, offers}], offering, borrowing}` |
| `ovos.peers.changed` | `{devices}` | a device came online, went offline, or changed its offers |
| `ovos.peers.offer.update` | `{ns, offer: true\|false, groups?}` | panel: what this device offers, and which groups |
| `ovos.peers.borrow.update` | `{ns, borrow: true\|false, from?}` | panel: what this device borrows, and from which device |
| `ovos.peers.permit` | `{device, ns, groups}` | panel, on the lender: what a device in the house may do here |
| `ovos.peers.house.setup` | `{type, …storage}` | start the house on this device |
| `ovos.peers.house.pair` | – | `{code}` – the code another device joins the house with, shown as a QR |
| `ovos.peers.house.join` | `{code}` | join the house |
| `ovos.peers.house.leave` | – | leave the house; its devices are forgotten here |
| `ovos.peers.test` | – | ask every lender something harmless (its first `read` request); `{ok}` or an error |
| `ovos.peers.sent` | `{id, delivered, unreachable, refused}` | sent: the end of an addressed send (2.4) |
| `ovos.peers.probe` | – | look again at once at what answers here – a skill answering an addressed offer has started |
| `ovos.peers.form` | – | the house's storage for the panel's forms – never the token or the code |

All of `ovos.peers.*` is the device's own business: only the device itself, through its control panel – never forwarded to or from a peer.

## 4. Connecting

### 4.1 Who may connect: my devices and the house

There are two kinds of group, and a device can be in one of each:

- **My devices** – the group from [ovos-PHAL-plugin-sync](https://github.com/emkay-voice/ovos-PHAL-plugin-sync) ("My Emkay"): one person's devices, sharing settings, skills and data – and with peers, lending to each other too.
- **The house** – everybody's devices in one home. It shares **only** offers: the IKEA lights, the Hue bridge, "say it in the kitchen". No settings, no skills, no data – the house never sees anyone's My Emkay, and family members never see each other's.

```
 Dad's devices (My Emkay)   Mum's devices (My Emkay)   kids' tablet (no My Emkay)
        │  │                       │                          │
        └──┴───────────┬───────────┴──────────────────────────┘
                       │  the house: offers only
              Pi by the router – lends ovos.home (IKEA)
```

- **Joining the house** is the same as joining My Emkay: a QR code, shown on the house's own page (Emkay Home's house page, or the control panel of the device that lends). Each family member's Emkay joins the house – with or without a My Emkay of its own.
- **The house has its own secret and its own storage.** That is the point: a lender in the house never holds any person's My Emkay secret.
- **Who may do what is set per device in the house** (on the lender's page): the guest room tablet may ask what's on but not turn anything on or off – the home contract's `read` / `control` groups.
- A borrower looks for an offer in **My devices first, then the house**.

Peers keeps its own folder in each group's storage (`<peers group id>/<device id>.sealed`, next to sync's but never mixed with it), sealed with a key derived from that group's secret. A device's peers file holds its name, kind, its offers, whether it is online now, and the connection offers in part 4.2.

### 4.2 The connection: WebRTC

A browser can't be a server, and a page on `https://app.emkay.ai` may not open `ws://192.168.…`. A `wss://` address on the LAN needs a certificate the browser trusts – the same problem Emkay Home has. So the connection between two devices is a **WebRTC data channel**:

- **Browsers have it built in**; a normal OVOS uses [aiortc](https://github.com/aiortc/aiortc). Two browsers can connect to each other too.
- **Encrypted from the start** (DTLS), with no certificates to make, install or renew.
- **Only the group can connect.** The connection offers (SDP, with each side's DTLS fingerprint) are exchanged through the sealed peers files. Only a device with the group secret can read or write them, so only the group can connect – and a device in the middle can't pretend to be one.
- **On the LAN only.** Two devices on the same network find each other with no help from outside. **Peers uses no STUN server and no relay (TURN)**: a STUN server is a stranger's server that learns the house's public address every time a device connects, and that is not what "everything stays in the house" means. Devices that are not on the same network don't lend to each other live – that is what sync is for (the work PC and home).

Once connected, a data channel stays open. Connecting again after a device went to sleep or changed network goes through the storage again (part 8: how fast that is).

### 4.3 What goes over it

JSON, one object per message:

```
{"v": 1, "op": "hello",   "device", "name", "kind", "room", "offers", "borrowing"}
{"v": 1, "op": "request", "id", "message": {"type", "data", "context"}, "timeout_ms"}
{"v": 1, "op": "response","id", "message": {…}}
{"v": 1, "op": "event",   "message": {…}}
{"v": 1, "op": "error",   "id", "code"}
```

Binary (audio) is not in 0.1 (part 7).

## 5. Privacy and who may do what

- **Never across, whatever the configuration:** `recognizer_loop:*`, `speak`, `mycroft.audio.*`, `ovos.common_play.*`, anything under `ovos.utterance`/`intent` handling, `mycroft.skills.*`, `ovos.pip.*`, `configuration.*`, `ovos.sync.*` and `ovos.peers.*`. A user who writes one of these into an offer gets it refused in the log, not forwarded.
- **Only the offered message types** cross, only in the groups the lender allows, and only to the device that asked (events: to devices that borrow the offer).
- **Guardian sees it.** Every request sent to or received from a peer is noted in the network log on both devices (which device, which message type, ok or not – not the data), so "what happened?" can say *"asked the Pi by the router to turn off a light"*.
- **The lender decides.** A device's own control panel says what it offers and to whom; the borrower can only turn borrowing off, never make a lender give more.

## 6. Configuration

In mycroft.conf under `PHAL."ovos-PHAL-plugin-peers"`:

```json
{
  "enabled": true,
  "offer": ["ovos.home"],
  "offer_groups": {"ovos.home": ["read", "control"]},
  "custom_offers": [],
  "borrow": {"ovos.home": {"enabled": true, "from": null}},
  "room": "kitchen"
}
```

- `offer` names presets or `custom_offers` (objects as in 2.2). An addressed preset needs no entry: it is offered where it is answered (2.4).
- `room` is the room this device stands in, so an addressed message can name the room. Empty: only the device's name.
- A `controlpanel.json` page, **Shared between my devices**: the group's devices and whether they are online, what this device offers (and to whom), what it borrows (and from whom), and a test button ("ask the Pi something").

## 7. Scope

**In 0.1:** My devices (sync's group) and the house, WebRTC between devices on the LAN (no STUN), requests/responses and events, one lender per namespace, the `ovos.home` preset, the panel page, Guardian notes, errors as in 3.2. First test: an Emkay in a browser borrowing `ovos.home` from an OVOS with `ovos-home-plugin-demo`.

**In 0.2:** addressed offers (2.4) and the `ovos.intercom` preset – [ovos-skill-intercom](https://github.com/emkay-voice/ovos-skill-intercom) sends through them: "send a message to the bedroom", "say it in the kitchen", "say it on all devices". Reminders and home alarms on every device (emkay-home#50) use the same piece next.

**Next:**

- **MIDI** – a device with a keyboard or a real synth lends `ovos.phal.midi.*`.
- **A browser's senses** – a phone lends what [ovos-phal-plugin-browser](https://github.com/emkay-voice/ovos-phal-plugin-browser) can give (location, light, camera snapshot) to a Pi that has none – still off by default, and asked on the phone.
- **Ask the others** – when nothing on this device can answer, an opt-in last step in the pipeline: *"I can't do that here – shall I ask the work PC?"*. Opt-in and last, because fallback by utterance is easily grabbed by solvers before it.

**Later, maybe:** binary messages for STT/TTS on a device with a GPU (overlaps emkay-home#13); a peer brand in the home manager, so two houses' homes can be one.

**Never – on purpose:** a central device that everything goes through; forwarding the whole bus; anything for devices outside the group; a relay server run by Emkay.

## 7.1 What else is worth lending

Music, a persona and the family calendar – the house lends what belongs to
the household, My Emkay carries what belongs to you, and the thinking stays
on each Emkay: [docs/LENDING.md](docs/LENDING.md).

## 8. Open

1. **The name.** *peers* says what it is but not what it's for. *hub* is taken in the home contract (the IKEA hub, the Hue bridge) and suggests a centre. *mesh* says how, not what. Other ideas: *neighbours* (devices helping each other), *lend*. In Emkay's own menu it can be words, not a name: *"My other devices can help"*.
2. **How fast connecting is.** Exchanging connection offers through GitHub takes seconds, not milliseconds. Fine once, annoying after every sleep. Ideas: keep the channel alive with pings; when a device is served from Emkay Home, use Home's own address as a faster meeting point.
3. **The house's storage.** My Emkay's default is a private GitHub repository. For the house, the natural place is the house itself (Emkay Home or the lending device) – but a browser can only talk to it over https with a certificate it trusts, which is the problem WebRTC was chosen to avoid. Until that is solved, the house uses the same kinds of storage as My Emkay, set up by whoever sets up the house.
4. **LAN without STUN, on real devices.** Chrome hides a device's local address behind a `.local` name. Between a browser and a normal OVOS this works (the OVOS gives its real address); between two browsers it depends on mDNS working on the network. Test on the S24, the Lenovo tablet and an iPhone before 0.1.
5. **Plugins declaring their own offers.** Presets in peers are fine for a start. Later a plugin could ship an `offer.json` the way it ships a `controlpanel.json`.
6. **Two browsers.** The intercom is mostly Emkay to Emkay – browser to browser, the case in 4 that depends on mDNS on the network. If that fails on real devices, can a device in the house (Emkay Home, or the OVOS lending the home) pass messages between two browsers? It is on the LAN and belongs to the house, so not a stranger's relay as in 4.2 – but it is a relay, and that needs deciding.
6. **HiveMind.** Its protocol already has a `SHARED_BUS` message and mesh-like `PROPAGATE`/`ESCALATE`. Worth asking whether "lend a namespace, keep your own brain" could be a HiveMind mode rather than its own thing – after there is something working to show.
