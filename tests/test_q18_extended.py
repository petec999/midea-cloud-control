"""Regression vectors from issue 1118, comment 7824356497 (2026-12-17)."""
import importlib.util
import sys
import types
from pathlib import Path
import unittest

pkg = types.ModuleType("q18_offline")
pkg.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components/midea_cloud_control")]
sys.modules[pkg.__name__] = pkg
from q18_offline.q18_extended import build_extended_query, decode_extended

VECTORS = [
("AA20AC00000000000203C12101412E310005DF00563A665C29000000000001212B", {"frequency_hz":46,"target_frequency_hz":49}),
("AA20AC00000000000203C121014400520902670000000002C50000000000011C60", {"session_byte":2,"session_raw":"0002c500","input_power_raw":"000000"}),
("AA20AC00000000000203C121014700FC06010600D1040000000000000000010224", {"compressor_power_w":1233}),
("AA20AC00000000000203C121014117170002E300543D6B5B220000000000015D21", {"frequency_hz":23,"target_frequency_hz":23}),
("AA20AC00000000000203C121014400520902670000000007C50000000000014A2D", {"session_byte":7,"session_raw":"0007c500","input_power_raw":"000000"}),
("AA20AC00000000000203C121014700FF03010600BC01000000000000000001D866", {"compressor_power_w":444}),
]

class ExtendedTest(unittest.TestCase):
    def test_queries(self):
        for group, expected in [(0x41,"aa11ac000000000002034121014100013c5d"),(0x44,"aa11ac00000000000203412101440001098d"),(0x47,"aa11ac00000000000203412101470001eda6")]:
            v2 = build_extended_query(group,2)
            self.assertEqual(v2.hex(),expected)
            v0 = build_extended_query(group,0)
            self.assertEqual(v0[10:-1],v2[10:-1])
            self.assertEqual(v0[-1],(v2[-1]+2)%256)
    def test_responses(self):
        for raw, expected in VECTORS:
            with self.subTest(raw=raw):
                frame = bytes.fromhex(raw)
                for protocol in (2,0):
                    variant = bytearray(frame)
                    variant[8] = protocol
                    variant[-1] = -sum(variant[1:-1]) & 255
                    result = decode_extended(bytes(variant))
                    self.assertEqual(result["protocol"],protocol)
                    for key,value in expected.items():
                        self.assertEqual(result[key],value)
    def test_corruption(self):
        frame = bytes.fromhex(VECTORS[0][0])
        for bad in (frame[:-1],frame[:-1]+bytes([frame[-1]^1])):
            with self.assertRaises(ValueError):
                decode_extended(bad)
        bad = bytearray(frame)
        bad[14] ^= 1
        bad[-1] = -sum(bad[1:-1]) & 255
        with self.assertRaises(ValueError):
            decode_extended(bytes(bad))

if __name__ == "__main__":
    unittest.main()
