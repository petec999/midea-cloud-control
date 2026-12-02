"""Fixed Q18 vectors derived independently from the vendor Lua CRC table."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("q18_read", Path(__file__).resolve().parents[1] / "custom_components/midea_cloud_control/q18_read.py")
q = importlib.util.module_from_spec(spec)
spec.loader.exec_module(q)

class Q18Test(unittest.TestCase):
    def test_vectors(self):
        for mode, expected in [["q18_thermal","aa10ac00000000000003b1019000215886"],["q18_icheck","aa10ac00000000000003b101910021f3ea"],["q18_power","aa20ac000000000000034121014400000000000000000000000000000000211554"],["q18_humidity","aa20ac0000000000000341210145000000000000000000000000000000002177f1"]]:
            with self.subTest(mode=mode):
                frame = q.build_frame(mode, 33)
                self.assertEqual(frame.hex(), expected)
                self.assertEqual(frame[1] + 1, len(frame))
                self.assertEqual(sum(frame[1:]) % 256, 0)
                self.assertTrue(q.inspect_reply(frame)["crc_valid"])

    def test_reject_unknown(self):
        with self.assertRaises(ValueError):
            q.build_frame("set")
    def test_reject_corrupt(self):
        frame = q.build_frame("q18_thermal", 33)
        with self.assertRaises(ValueError):
            q.inspect_reply(frame[:-1] + bytes([frame[-1] ^ 1]))

if __name__ == "__main__":
    unittest.main()
