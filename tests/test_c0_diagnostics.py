"""Offline regression tests for the opt-in C0 research sensor."""
import importlib.util
from pathlib import Path
import unittest

path = Path(__file__).resolve().parents[1] / "custom_components/midea_cloud_control/c0_diagnostics.py"
spec = importlib.util.spec_from_file_location("c0_diagnostics_test", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
snapshot = module.c0_snapshot


class C0Tests(unittest.TestCase):
    def test_published_defrost_capture(self):
        # Actual UART reply on a different unit (MideaUART issue #18).
        frame = bytes.fromhex("AA 22 AC 00 00 00 00 00 03 03 C0 01 87 66 7F 7F 00 3C 80 00 02 62 36 00 00 00 00 00 00 00 00 00 4F 89 52")
        payload = frame[10:-2]
        result = snapshot(payload)
        self.assertEqual(result["byte_16_raw"], 0)
        self.assertFalse(result["defrost_verified"])
        self.assertEqual(result["payload_hex"], payload.hex())

    def test_candidate_protection_code_is_not_defrost(self):
        payload = bytes([0xC0] + [0] * 15 + [25, 0, 0])
        result = snapshot(payload)
        self.assertEqual(result["byte_16_raw"], 25)
        self.assertEqual(result["payload_length"], 19)
        self.assertFalse(result["defrost_verified"])
        self.assertNotIn("defrost", result)

    def test_does_not_accept_cloud_envelope_or_other_group(self):
        for payload in (None, b"", b"\xc0", b"\xaa" * 19, b"\xc1" * 19, b"\xc0" * 101, "c0" * 19):
            with self.subTest(payload=payload):
                self.assertIsNone(snapshot(payload))

    def test_no_trailing_padding_or_invented_values(self):
        payload = bytes([0xC0] + [0] * 18)
        result = snapshot(payload)
        self.assertEqual(len(result["payload_hex"]), 38)
        self.assertEqual(result["byte_16_raw"], 0)
        self.assertNotIn("compressor_frequency", result)
        self.assertNotIn("power_W", result)


if __name__ == "__main__":
    unittest.main()
