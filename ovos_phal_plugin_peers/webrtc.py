"""WebRTC data channels with aiortc, for a normal OVOS (a Pi, a PC, Emkay Home).

In a browser (Emkay) the browser's own WebRTC does the same job; it plugs in
as another connector with the same four methods (entry point group
``ovos.peers.connector``).

**No STUN and no TURN, ever.** aiortc asks Google's STUN server when no ICE
servers are given, so an empty list is passed on purpose: devices meet on
the LAN only, and nobody outside the house learns that they do.
"""
import asyncio
import threading

from ovos_utils.log import LOG

from ovos_phal_plugin_peers.link import Link

NAME = "ovos-PHAL-plugin-peers"
LABEL = "ovos-peers"
WAIT = 20


class ChannelLink(Link):
    def __init__(self, device, channel, pc, loop):
        super().__init__(device)
        self.channel, self.pc, self.loop = channel, pc, loop

    def _send(self, text):
        if self.channel.readyState != "open":
            raise ConnectionError("the channel is closed")
        self.loop.call_soon_threadsafe(self.channel.send, text)

    def _close(self):
        if not self.loop.is_closed():
            asyncio.run_coroutine_threadsafe(self.pc.close(), self.loop)


class AiortcConnector:
    """offer / answer / accept give and take SDP as text; on_link(link) is
    called (from the connector's own thread) when a channel opens."""

    def __init__(self, on_link=None):
        from aiortc import RTCConfiguration    # noqa: F401 - fail here if it isn't installed
        self.on_link = on_link
        self.pcs = {}
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name="peers-webrtc", daemon=True)
        self.thread.start()

    def _run(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(WAIT)

    async def _new(self, device):
        from aiortc import RTCConfiguration, RTCPeerConnection
        old = self.pcs.pop(device, None)
        if old:
            await old.close()
        pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))     # the LAN only
        self.pcs[device] = pc

        @pc.on("connectionstatechange")
        async def changed():
            if pc.connectionState in ("failed", "closed") and self.pcs.get(device) is pc:
                self.pcs.pop(device, None)
                await pc.close()
        return pc

    def _wire(self, device, pc, channel):
        link = ChannelLink(device, channel, pc, self.loop)

        def opened():
            if self.on_link:
                try:
                    self.on_link(link)
                except Exception as e:
                    LOG.error(f"{NAME}: {e}")

        channel.on("message", lambda text: link.received(text) if isinstance(text, str) else None)
        channel.on("close", link.close)
        if channel.readyState == "open":
            opened()
        else:
            channel.on("open", opened)

    def offer(self, device) -> str:
        async def go():
            pc = await self._new(device)
            self._wire(device, pc, pc.createDataChannel(LABEL, ordered=True))
            await pc.setLocalDescription(await pc.createOffer())     # gathers the LAN addresses
            return pc.localDescription.sdp
        return self._run(go())

    def answer(self, device, sdp) -> str:
        async def go():
            from aiortc import RTCSessionDescription
            pc = await self._new(device)
            pc.on("datachannel", lambda channel: self._wire(device, pc, channel))
            await pc.setRemoteDescription(RTCSessionDescription(sdp, "offer"))
            await pc.setLocalDescription(await pc.createAnswer())
            return pc.localDescription.sdp
        return self._run(go())

    def accept(self, device, sdp):
        async def go():
            from aiortc import RTCSessionDescription
            pc = self.pcs.get(device)
            if pc is None:
                raise ConnectionError("no offer was made to that device")
            await pc.setRemoteDescription(RTCSessionDescription(sdp, "answer"))
        self._run(go())

    def close(self):
        async def go():
            for pc in list(self.pcs.values()):
                await pc.close()
            self.pcs.clear()
            # links closed just before may still be closing their connection
            others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            if others:
                await asyncio.wait(others, timeout=2)
        try:
            self._run(go())
        except Exception:
            pass
        self.loop.call_soon_threadsafe(self.loop.stop)


def make(on_link=None):
    """The connector for this device: aiortc if installed, else one an
    installed package brings (``ovos.peers.connector``), else None - then
    this device knows the others and what they lend, but connects to none."""
    try:
        return AiortcConnector(on_link)
    except ImportError:
        pass
    from importlib import metadata
    try:
        for ep in metadata.entry_points(group="ovos.peers.connector"):
            return ep.load()(on_link)
    except Exception as e:
        LOG.warning(f"{NAME}: no connector: {e}")
    return None
