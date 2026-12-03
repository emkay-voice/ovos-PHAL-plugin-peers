"""A real WebRTC connection between two connectors on this machine, with no
STUN server: the same as two devices on one LAN."""
import threading

import pytest

pytest.importorskip("aiortc")

from ovos_phal_plugin_peers.webrtc import AiortcConnector  # noqa: E402


def test_two_devices_connect_on_the_lan_only():
    links = {}
    opened = threading.Event()

    def got(name):
        def on_link(link):
            links[name] = link
            if len(links) == 2:
                opened.set()
        return on_link

    pi, tab = AiortcConnector(got("pi")), AiortcConnector(got("tab"))
    try:
        offer = tab.offer("pi")
        assert "stun:" not in offer and "relay" not in offer
        answer = pi.answer("tab", offer)
        tab.accept("pi", answer)
        assert opened.wait(15), "the data channel never opened"
        heard = threading.Event()
        links["pi"].on_frame = lambda link, frame: heard.set() if frame["op"] == "hello" else None
        assert links["tab"].send("hello", device="tab")
        assert heard.wait(5)
        assert links["pi"].device == "tab" and links["tab"].device == "pi"
    finally:
        pi.close()
        tab.close()
