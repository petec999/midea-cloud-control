"""Offline regression tests for existing LAN credential cache inventory."""
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

path = Path(__file__).resolve().parents[1] / "tools" / "audit-existing-v3-cache.py"
spec = importlib.util.spec_from_file_location("cache_audit", path)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

def setup(root, *, id_value="123456789", with_cache=True, with_pair=True):
    store = root / ".storage"
    store.mkdir()
    contents = {
        "data": {"entries": [
            {"domain": "midea_cloud_control",
             "data": {"appliance_name": "Jaśminowa", "appliance_id": id_value}}
        ]}
    }
    (store / "core.config_entries").write_text(json.dumps(contents))
    if with_cache:
        target = store / "midea_ac_lan"
        target.mkdir()
        data = {"token": "a" * 64, "key": "b" * 32} if with_pair else {"other": 1}
        (target / (id_value + ".json")).write_text(json.dumps(data))

class CacheAuditTests(unittest.TestCase):
    def test_exact_matching_file_and_pair(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            setup(root)
            output = tool.audit(root)
            self.assertEqual(output["result"], "matching_cache_present")
            self.assertEqual(output["token_key_shape"], "present_unverified")
            self.assertNotIn("a" * 64, json.dumps(output))
            self.assertEqual(output["cloud_requests"], 0)

    def test_cache_missing(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            setup(root, with_cache=False)
            self.assertEqual(tool.audit(root)["result"], "cache_directory_absent")

    def test_other_device_not_used(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            setup(root)
            (root / ".storage" / "midea_ac_lan" / "123456789.json").rename(
                root / ".storage" / "midea_ac_lan" / "987654321.json")
            self.assertEqual(tool.audit(root)["result"], "matching_cache_absent")

    def test_wrong_name_not_matched(self):
        self.assertEqual(tool.matching_appliance_ids(
            {"data": {"entries": [{"domain": "midea_cloud_control",
                "data": {"appliance_name": "Other", "appliance_id": "123"}}]}}), [])

    def test_wrong_secret_shape(self):
        self.assertFalse(tool.credential_pair_present({"token": "a"*64}))
        self.assertFalse(tool.credential_pair_present({"token": "123", "key": "123"}))

    def test_symlink_refused(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            setup(root)
            cache = root / ".storage" / "midea_ac_lan" / "123456789.json"
            cache.unlink()
            cache.symlink_to(root / ".storage" / "core.config_entries")
            self.assertEqual(tool.audit(root)["result"], "matching_cache_unreadable")

    def test_broken_json_no_contents(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            setup(root)
            p = root / ".storage" / "midea_ac_lan" / "123456789.json"
            p.write_text('{ "password": "unprintable-secret"')
            self.assertEqual(tool.audit(root)["result"], "matching_cache_unreadable")

if __name__ == "__main__":
    unittest.main()
