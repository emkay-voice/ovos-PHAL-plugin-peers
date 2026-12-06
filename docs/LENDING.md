# What the house lends – music, a persona, the calendar and lists

Part two of peers: what is worth lending besides the home. Read
[SPEC.md](../SPEC.md) first – this builds on its offers, groups, permits and
privacy rules, and changes none of them.

## 1. The rule

**The house lends what belongs to the household, My Emkay carries what
belongs to you, and the thinking stays on each Emkay.**

An Emkay borrows a *tool* the browser doesn't have – hardware, the network,
a key, a lot of compute – never the thinking itself:

| Lend | Don't lend |
|---|---|
| a search the house can do (the NAS, Jellyfin) | the intent pipeline, or a "send everything to the house" fallback |
| a question to a model the house can run | what was heard, or the session |
| the household's accounts (the family calendar) | a person's own accounts – those are My Emkay's (sync), sealed between their own devices |
| | state and settings – My Emkay's too |

Every borrowed thing must fail gracefully: the house is off → Emkay says so in
a sentence and does what it can itself (SPEC.md 3.2). Every borrowed request
is in the network log (`ovos.network.request`, kind "peer"), so Guardian shows
"sendt til huset" with what was sent.

## 2. A change to peers: an offer names its answer

Today a lender's answer is `<request>.response` (SPEC.md 3.1). OVOS has
request/answer pairs that don't follow it – `ovos.persona.query` is answered
on `ovos.persona.answer`. An offer may now say so:

```json
{"ns": "ovos.persona",
 "requests": {"read": ["ovos.persona.query", "ovos.persona.list"]},
 "answers": {"ovos.persona.query": "ovos.persona.answer"}}
```

- `answers` maps a request to its answer type; a request not in it is answered
  on `<request>.response`, as now. The answer type must be in the offer's
  namespace and not on NEVER.
- The lender matches the answer to the request the way it does now (the
  request id in the context); the borrower emits it with the answer type,
  as `message.reply(type)`. The type is the offer's, never what the lender
  sends: a lender can't make a borrower emit anything but the answer.
- When the lender can't be reached, peers' own answer (SPEC.md 3.2) comes on
  the answer type too, so the skill waits for one type only.
- Every answer from a lender – and peers' own answer for it – carries
  `context.peers.from`. That tells the house's answer from one made on the
  device itself: a device with ovos-persona of its own also answers
  `ovos.persona.query` (with no response for a persona it doesn't have).

Two more fields, which the persona needs too:

- `timeout`: seconds a request may take (a large model thinks longer than a
  lamp turns off). Without it, peers' own `timeout` (5 s).
- `opt_in`: a device borrows the offer only when it is turned on there
  (`ovos.peers.borrow.update {"ns", "borrow": true}`). Without it, an offer
  is borrowed automatically, as now.

Done in 0.0.1a11.

## 3. Music: the house searches, Emkay plays

`ovos.common_play.*` is on NEVER and stays there: OCP is the Emkay's own player
and its own search. What the house lends is a **search of its own media**,
through a small contract of its own.

### 3.1 The contract (`ovos.media`)

| Request (group) | Data | Answer (`.response`) |
|---|---|---|
| `ovos.media.search` (read) | `{"signals", "lang", "supported_playback_types"?, "blocked_genres"?, "region"?}` | `{"results": [release…]}` within 4 s |
| `ovos.media.featured` (read) | `{"media_type"?, "lang"?}` | `{"results": [release…]}` – for "play something" |

The request is a MediaProvider's own `search()` call over the bus
(`ovos_plugin_manager.templates.media_provider`): `signals` is the query as
mediavocab's `Signals`, the rest the request's environment, all as plain
JSON. A release is mediavocab's `Release` as JSON (title, artist, album,
image, duration, media type, playback, `match_confidence`, `uri`) – with
`uri` an **https address on the house's own origin** (part 3.3).

### 3.2 The two sides – MediaProviders, the new OCP way

MediaProviders (`opm.media.provider`) are the in-process replacement for the
old OCP search skills: the OCP pipeline loads them and asks each one to
search (one method, `search(signals, …) -> [Release]`). Both sides are made
of them – no OCP skill, and no OCP player in the house:

- **The house** runs [ovos-PHAL-plugin-media-lender](https://github.com/emkay-voice/ovos-PHAL-plugin-media-lender)
  (a PHAL plugin of its own, for any OVOS; Emkay Home runs it in emkay_home):
  it loads the house's own MediaProviders with OPM (its music folder or NAS
  share, radio, the news, YouTube, SoundCloud, Bandcamp …) and, on
  `ovos.media.search`, asks them itself and answers with the best releases,
  their streams made into house addresses (3.3). Only searching – nothing is
  played in the house.
- **The Emkay** has [ovos-media-provider-peer](https://github.com/emkay-voice/ovos-media-provider-peer): a MediaProvider that, while
  `ovos.media` is borrowed, searches by asking `ovos.media.search` and returns
  the house's releases as its own (named after the lender, e.g. "Huset").
  Emkay's OCP picks among them and its own providers' results as usual, and
  plays it itself. Not borrowed, or the house away → `[]`, as a provider does
  when it can't serve a query – at once: it asks peers what is borrowed
  (`ovos.peers.get`, kept half a minute), so a search never waits for a house
  that isn't there. Only a lender's answer counts (`context.peers.from`).
  Like ovos-peer-persona-plugin, it is for any OVOS with peers, not only Emkay.

### 3.3 Streams the browser can play

The browser plays from the house: an address it can reach, over https, with
CORS (and Private Network Access, for Emkay from app.emkay.ai playing from the
house's LAN address). The lender serves each result at
`https://<house>/media/<token>` (Caddy → its small server), the token naming
one track for 24 hours, so no share, key or account reaches the Emkay. A file
is played with Range, so seeking works; a stream is fetched by the house and
passed on. What needs resolving – a `"{sei}//…"`, or a YouTube, SoundCloud or
Bandcamp page as their providers give – is resolved only when it is played,
so it is fresh: by OCP's stream extractors, and by yt-dlp for those pages.
YouTube's addresses are made for the address that asked: the house, and it is
the house that fetches.

### 3.4 The house's speakers (`ovos.media.output`)

"Spil Kim Larsen i stuen" – the house plays it on the speaker in the living
room. The house plays nothing itself either: it tells a speaker to fetch the
address, and the speaker does.

- **The house** runs [ovos-PHAL-plugin-media-output](https://github.com/emkay-voice/ovos-PHAL-plugin-media-output)
  (a PHAL plugin for any OVOS; its contract is its SPEC.md): a manager with
  output plugins, one per kind of speaker – Chromecasts and DLNA renderers
  found on the network ([cast](https://github.com/emkay-voice/ovos-media-output-plugin-cast)),
  a Snapcast server's groups ([snapcast](https://github.com/emkay-voice/ovos-media-output-plugin-snapcast)),
  Home Assistant's media players through the link
  ([ha](https://github.com/emkay-voice/ovos-media-output-plugin-ha)). Each
  speaker has a room: its HA area or Snapcast group's name, or the one given
  on the control panel's page "Speakers". It lends the preset
  `ovos.media.output`: `get` and `state` to read; `play`, `pause`, `resume`,
  `stop` and `volume` to control; the event `ovos.media.output.changed`. The
  page's messages (`ovos.media.output.panel.*`) never cross.
- **The Emkay**'s [ovos-media-provider-peer](https://github.com/emkay-voice/ovos-media-provider-peer),
  while it borrows the speakers as well as the music, asks the house for its
  rooms (`ovos.media.output.get`, kept a minute). A room said at the end of
  what to play ("i stuen", "in the kitchen"; "stuen" is "Stue") is cut from
  the search, and the house's results are made `house-room////:` uris: where
  and what. The package's ovos-audio backend for them asks the house to
  `play` the address in the room, and to pause, resume and stop it there, so
  "pause" and "stop" said to the Emkay work as for its own music. No room
  said: the Emkay plays it itself, as before.
- **The address**: the house's own `https://<house>/media/<token>` (3.3). A
  Chromecast won't take an https address with the house's own certificate,
  so the house rewrites it to plain http on the LAN for its speakers
  (the manager's `rewrite`: Emkay Home sends the speakers to the lender's
  server directly).

Done in 0.1.1.

## 4. A persona: the house's model, only when Emkay gives up

The house can run a large model (Ollama, on a GPU); a tablet can't.

- **The house** lends `ovos.persona` (preset below), from its own
  ovos-persona: `ovos.persona.query` → `ovos.persona.answer`
  (OVOS-PERSONA-1 §8.5, stateless, bypassing its pipeline),
  `ovos.persona.list` → `ovos.persona.list.response`.
- **The Emkay** gets a persona of its own that asks the house's – the OVOS
  way, so any OVOS with peers can do the same:
  [ovos-peer-persona-plugin](https://github.com/emkay-voice/ovos-peer-persona-plugin).
  Its PHAL part makes each persona the house lends a persona on the Emkay
  while `ovos.persona` is borrowed (a file in ovos-persona's personas folder,
  registered at once with `ovos.persona.register`, OpenVoiceOS/ovos-persona#257);
  its solver asks the house out of band and takes only the house's answer.
  The Emkay's own ovos-persona then answers with it what nothing else on the
  Emkay knew (`handle_fallback`, the house's persona as default; persona-low
  before the low fallbacks), and it can be asked by name. The Emkay's own
  pipeline decides; the house only answers a question. (First built as a
  fallback skill, ovos-skill-house-persona – replaced by this.)
- It is a choice, shown in **Hvor skal Emkay tænke?** under *Her på enheden*
  as a third switch, off by default: *Spørg husets assistent, når jeg ikke
  ved det* ("the text of what I asked is sent to the house").
- The utterance's text leaves the device: Guardian shows it, and *Kun
  lokalt* turns the switch off (the house is on the LAN, but it is still
  another device).

```python
"ovos.persona": {
    "ns": "ovos.persona", "title": "The house's assistant", "plugin": "ovos-persona",
    "requests": {"read": ["ovos.persona.query", "ovos.persona.list"]},
    "answers": {"ovos.persona.query": "ovos.persona.answer"},
    "events": [], "groups": ["read"],
    "timeout": 30, "opt_in": True,
}
```

- **The switch is peers' borrowing.** `ovos.persona` is opt-in: nothing is
  borrowed until `ovos.peers.borrow.update {"ns": "ovos.persona", "borrow":
  true}`. In Emkay the switch also installs ovos-persona and the plugin (Emkay
  doesn't ship ovos-persona: it slows the start) and takes them out again
  when turned off (emkay-voice/emkay#204).
- **Kun lokalt** (`ovos.local_only {"enabled": true}`): the plugin turns
  borrowing off, so the switch is off when local only ends.
- **The house** writes its persona and lends `ovos.persona` when its assistant
  is turned on on the house page (emkay-home#64) – off by default.

## 5. The calendar, the lists and schedules

The family calendar, the shopping list and the household's schedules – the
same shape as the home: one contract, a manager, sources as plugins. Its own
spec: [ovos-PHAL-plugin-calendar's SPEC.md](https://github.com/emkay-voice/ovos-PHAL-plugin-calendar/blob/main/SPEC.md).
In short:

- **Working with what OVOS has.** [ovos-skill-alerts](https://github.com/OpenVoiceOS/ovos-skill-alerts)
  (in `ovos-core[skills-essential]` and in Emkay) does alarms, timers,
  reminders, events and todo lists by voice. It keeps what rings, on the
  device, and is a source for what it holds; our skills set reminders in it
  over the bus (create and cancel: OpenVoiceOS/ovos-skill-alerts#508), the
  way the coach uses the jam band.
- **Our own skills** on the contract, for what alerts doesn't do:
  ovos-skill-calendar (one answer from yours and the family's), ovos-skill-lists
  (shared lists, ticked off on the screen), ovos-skill-schedule. A
  reminder they set is set in alerts, so alerts rings it.
- **The contract:** `ovos.calendar.*` (calendars, events) and `ovos.lists.*`
  (lists and their items), with the home contract's groups – *spørge* reads,
  *styre* may also add: a child's Emkay can see the family calendar and add
  to the shopping list without moving appointments, if the house says so.
- **Sources:** `my` (yours – built in, on the device; with
  ovos-calendar-plugin-sync it follows you to every Emkay of yours through My
  Emkay, and the manager itself knows nothing of sync),
  what alerts holds, a calendar address (ICS: school, sport, the bin collection), Home
  Assistant's calendar and to-do entities (which bring Google, Todoist, Bring!
  and more), CalDAV directly (Nextcloud, iCloud), and Google and Microsoft
  last (OAuth: your own app keys).
- **Schedules** are calendars of kind `schedule`: a week that repeats – the
  school week, work shifts, training, whose turn it is to cook – filled in on
  the panel page.
- **Whose is where:** a person's own calendars, lists and schedules are the
  `my` source, carried by My Emkay to all their devices
  (ovos-calendar-plugin-sync; alerts' own file isn't); the family's are the house's,
  lent with peers. Their keys (CalDAV, Home Assistant, Google) are set on the
  house and never leave it. The house's stays in the house: a device away
  from home (the work PC) doesn't see it – not copied through My Emkay, for
  now; a family whose calendar is in a service reachable from anywhere can
  give the work PC that source directly.
- **One answer:** an Emkay with a manager of its own has **the house** as one
  more source – so "hvad skal vi i dag?" answers once: *"I dag: tandlæge kl.
  10 – og i familiekalenderen: Emils fodbold kl. 16"*. Offers lent
  *alongside* a local namespace do it (peers' SPEC.md 2.3): the presets
  `ovos.calendar` and `ovos.lists` are, and the manager's built-in `house`
  source asks with the mark.

### 5.1 Who is home, and the internet

Only the house can look at the house's network – a browser can't. The house
runs [ovos-PHAL-plugin-network-scanner](https://github.com/emkay-voice/ovos-PHAL-plugin-network-scanner)
and lends three presets:

- **`ovos.netscan`** – asking only: who is home, is the internet there, what
  is on the network (a scan may take some seconds: `timeout` 40). Following a
  device and the plugin's settings are the house's control panel's, never
  lent.
- **`ovos.presence`** and **`ovos.internet`** – events only: someone came home
  or left, the internet went or came back. Their own namespaces, because the
  events are general on purpose (any presence source may send them), and an
  offer's messages must be inside its namespace. A device borrows them along
  with `ovos.netscan`, so a skill made in Emkay Blocks on the Emkay can start
  from them.

A preset with no requests of its own names a request to ask in the probe
(`probe`): a device that runs the scanner itself answers
`ovos.netscan.presence.get` and so borrows none of the three. The probe never
leaves the device.

## 6. In the menus

- **Emkay ⚙ → Forbindelser → Huset**, when joined, says what this Emkay
  borrows, from what peers borrows: *"Med · låner hjemmet, husets musik og
  familiens kalender"* on the row, the same in a sentence on the card
  (emkay-voice/emkay#209).
- **Hvor skal Emkay tænke?**: the persona switch (part 4); nothing else – music
  and the calendar are simply there when the house lends them.
- **The house page → Emkays i huset**: still one switch per Emkay, but it
  covers everything that can be changed – *"Må styre hjemmet og ændre
  kalender og lister"* or *"Må kun spørge"*; music and the assistant are only
  ever asked (emkay-voice/emkay-home#69). The house page stays simple; the
  control panel can do more.
- **The house's control panel → Kalender**: the calendars and lists' sources,
  the schedules filled in, calendar addresses (ovos-PHAL-plugin-calendar's page).
- **The house's control panel → Højttalere**: the speakers found and the
  room each stands in, Snapcast's server, the kinds turned on or off
  (ovos-PHAL-plugin-media-output's page). *Forbindelser → Huset* says "husets
  højttalere" among what is borrowed.

## 7. Open

- ~~The Emkay's calendar skill~~ – our own skills on the contract, working
  with ovos-skill-alerts (part 5; the calendar SPEC's own open questions are
  there).
- ~~Whether `ovos-media-lender` can run OCP's search without OCP's player~~ –
  it doesn't need to: it loads the house's MediaProviders with OPM and asks
  them itself (3.2).
- ~~How a `Release` crosses as JSON~~ – mediavocab's own (pydantic:
  `model_dump(mode="json")`, `Release.model_validate`).
- ~~Tokens for streams~~ – per track, for 24 hours.

## 8. Order of work

1. peers: `answers` in offers (part 2), and the `ovos.persona` preset.
2. The persona: the Emkay's own persona asking the house's
   (ovos-peer-persona-plugin) and its switch – the smallest whole thing, and
   it proves part 2.
3. Music: `ovos.media` on the house (its MediaProviders searched,
   `/media/<token>`), then `ovos-media-provider-peer` on the Emkay. Then the
   house's speakers: `ovos.media.output` and its plugins, and "i stuen" on the
   Emkay (3.4).
4. Calendar and lists: the manager with the `my`, alerts and ICS sources, peers' presets and *alongside*; the calendar, lists and
   schedule skills; then Home Assistant and CalDAV as sources, Google
   and Microsoft last.
