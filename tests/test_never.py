"""What is never forwarded is never forwarded under its ovos.* name either."""
from ovos_bus_names import NAMES

from ovos_phal_plugin_peers.offers import never


def test_both_names_or_neither():
    for old, new in NAMES.items():
        assert never(old) == never(new), (old, new)


def test_heard_and_said_are_never_forwarded():
    for name in ("speak", "ovos.utterance.speak", "recognizer_loop:record_begin",
                 "ovos.listener.record.started", "mycroft.stop", "ovos.stop"):
        assert never(name)
