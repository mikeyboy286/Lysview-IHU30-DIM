"""Synthetic offline unit tests. These fixtures are NOT real video captures."""
import unittest
from dim30_stream import (
    MapStream, State, MAP_STREAM, MAIN_STREAM, SETTINGS, PICTURE, START,
    configuration, PacketError, MAX_PICTURE,
)

SPS = b"\x67\x42\x00\x1e"
PPS = b"\x68\xce"
CONFIG = b"\x01\x42\x00\x1e\xff\xe1\x00\x04" + SPS + b"\x01\x00\x02" + PPS
KEY = b"\x65\xaa"
INTER = b"\x41\xbb"


def packet(*nals):
    return b"".join(len(nal).to_bytes(4, "big") + nal for nal in nals)


class Tests(unittest.TestCase):
    def setUp(self):
        self.map = MapStream()
        self.map.connect(1)

    def test_config(self):
        self.assertEqual(configuration(CONFIG), (4, START + SPS + START + PPS))

    def test_main_never_touched(self):
        self.assertIsNone(self.map.feed(1, MAIN_STREAM, SETTINGS, CONFIG))
        self.map.lost(1, MAIN_STREAM)
        self.assertEqual(self.map.state, State.WAIT_CONFIG)

    def test_wait_for_key(self):
        self.assertIsNone(self.map.feed(1, MAP_STREAM, PICTURE, packet(KEY)))
        config = self.map.feed(1, MAP_STREAM, SETTINGS, CONFIG)
        self.assertTrue(config.is_config)
        self.assertIsNone(self.map.feed(1, MAP_STREAM, PICTURE, packet(INTER)))
        self.assertEqual(self.map.feed(1, MAP_STREAM, PICTURE, packet(KEY)).annex_b, START + KEY)
        self.assertEqual(self.map.state, State.RUNNING)
        self.assertEqual(self.map.feed(1, MAP_STREAM, PICTURE, packet(INTER)).annex_b, START + INTER)

    def test_bad_config(self):
        for config in (CONFIG[:-1], CONFIG + b"\x00", b"", CONFIG[:7], CONFIG[:4]+b"\xfe"+CONFIG[5:]):
            with self.assertRaises(PacketError):
                configuration(config)

    def test_bad_picture_latches(self):
        for i, bad in enumerate((b"\x00\x00\x00\x10\x65", b"\x00\x00\x00\x00",
                                packet(b"\xe5"), packet(KEY, INTER), b"x" * (MAX_PICTURE+1)), 2):
            self.map.connect(i)
            self.map.feed(i, MAP_STREAM, SETTINGS, CONFIG)
            self.assertIsNone(self.map.feed(i, MAP_STREAM, PICTURE, bad))
            self.assertEqual(self.map.state, State.FAILED)
            self.map.connect(i)
            self.assertIsNone(self.map.feed(i, MAP_STREAM, SETTINGS, CONFIG))

    def test_loss_then_reconnect(self):
        self.map.feed(1, MAP_STREAM, SETTINGS, CONFIG)
        self.map.feed(1, MAP_STREAM, PICTURE, packet(KEY))
        self.map.lost(1, MAP_STREAM)
        self.assertEqual(self.map.state, State.FAILED)
        self.assertIsNone(self.map.feed(1, MAP_STREAM, PICTURE, packet(KEY)))
        self.map.connect(2)
        self.assertIsNone(self.map.feed(1, MAP_STREAM, SETTINGS, CONFIG))
        self.assertEqual(self.map.state, State.WAIT_CONFIG)
        self.assertIsNotNone(self.map.feed(2, MAP_STREAM, SETTINGS, CONFIG))
        self.assertIsNotNone(self.map.feed(2, MAP_STREAM, PICTURE, packet(KEY)))
        self.map.disconnect(1)
        self.assertEqual(self.map.state, State.RUNNING)
        self.map.disconnect(2)
        self.assertEqual(self.map.state, State.DISCONNECTED)

    def test_session_disconnect_ignores_input(self):
        self.map.disconnect(1)
        self.assertIsNone(self.map.feed(1, MAP_STREAM, SETTINGS, CONFIG))
        self.assertEqual(self.map.state, State.DISCONNECTED)


if __name__ == "__main__":
    unittest.main(verbosity=2)
