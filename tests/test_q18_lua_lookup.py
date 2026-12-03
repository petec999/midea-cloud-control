"""Offline regression tests; all appliance identifiers are synthetic."""
import importlib.util
from pathlib import Path
import unittest

path = Path(__file__).resolve().parents[1] / "tools/q18_lua_lookup.py"
spec = importlib.util.spec_from_file_location("q18_lua_lookup", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

SN = "SYNTHETIC00000Q18EXAMPLE"
LEGACY = "/v1/appliance/protocol/lua/luaGet"
CBC = LEGACY + "Cbc"


class Q18LuaLookupTests(unittest.TestCase):
    def lookup(self, number=0, **changes):
        params = dict(device_type=0xAC, serial=SN, cloud_model_number=number,
                      manufacturer_code="0000")
        params.update(changes)
        return module.exact_lookup(**params)

    def test_explicit_zero_including_missing_cloud_value(self):
        for number in (0, "0", None, ""):
            with self.subTest(number=number):
                self.assertEqual(self.lookup(number)["modelNumber"], "0")

    def test_reject_other_subtypes_and_boolean(self):
        for number in (8, "5120", False, 0.0, "00000Q18"):
            with self.subTest(number=number), self.assertRaisesRegex(ValueError, "conflicting_cloud_model_number"):
                self.lookup(number)

    def test_wrong_identity(self):
        for changes in ({"device_type": 0xC3}, {"serial": SN.replace("Q18", "Q1A")},
                        {"serial": "encrypted_or_unknown"}, {"manufacturer_code": None}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.lookup(**changes)

    def test_legacy_library_omits_subtype(self):
        expected = self.lookup()
        original = {k: v for k, v in expected.items() if k != "modelNumber"}
        original["version"] = "0"
        result = module.bind_lookup(LEGACY, original, expected)
        self.assertEqual(result["modelNumber"], "0")
        self.assertNotIn("modelNumber", original)
        self.assertEqual(result["version"], "0")

    def test_cbc_endpoint_accepts_explicit_zero(self):
        expected = self.lookup()
        self.assertEqual(module.bind_lookup(CBC, expected, expected), expected)

    def test_wrong_endpoint_or_target_rejected(self):
        expected = self.lookup()
        for endpoint, data in (("/v1/appliance/transparent/send", expected),
                               (LEGACY, {**expected, "applianceSn": "wrong"}),
                               (LEGACY, {**expected, "applianceMFCode": "FFFF"}),
                               (LEGACY, {**expected, "modelNumber": "8"}),
                               (LEGACY, {**expected, "modelNumber": False})):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                module.bind_lookup(endpoint, data, expected)


if __name__ == "__main__":
    unittest.main()
