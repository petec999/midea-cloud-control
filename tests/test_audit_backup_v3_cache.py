"""Synthetic backup inventories: no real config, network, extraction or credentials."""
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
spec = importlib.util.spec_from_file_location("backup_cache", TOOLS / "audit-backup-v3-cache.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def add(archive, name, data):
    member = tarfile.TarInfo(name)
    member.size = len(data)
    archive.addfile(member, io.BytesIO(data))


def write_backup(path, names=None):
    if names is None:
        payload = b"synthetic unreadable data"
    else:
        inner = io.BytesIO()
        with tarfile.open(fileobj=inner, mode="w:gz") as archive:
            for name in names:
                add(archive, name, b"synthetic")
        payload = inner.getvalue()
    with tarfile.open(path, mode="w") as archive:
        add(archive, "backup.json", b"{}")
        add(archive, "homeassistant.tar.gz", payload)


class BackupInventoryTests(unittest.TestCase):
    def test_exact_target_and_opaque_archives(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "config"
            storage = config / ".storage"
            storage.mkdir(parents=True)
            (storage / "core.config_entries").write_text(json.dumps({
                "data": {"entries": [{"domain": "midea_cloud_control", "data": {
                    "appliance_name": "Jaśminowa", "appliance_id": "123"}}]}}))
            backups = root / "backups"
            backups.mkdir()
            write_backup(backups / "a.tar", ["./data/.storage/midea_ac_lan/123.json"])
            write_backup(backups / "b.tar", ["./data/.storage/midea_ac_lan/456.json",
                                             "data/midea-devices.json"])
            write_backup(backups / "c.tar")
            result = audit.audit(config, (backups,))
            self.assertEqual(result["matching_cache_archives"], 1)
            self.assertEqual(result["other_cache_inventory_archives"], 1)
            self.assertEqual(result["results"], {"inspected": 2, "unreadable_or_encrypted": 1})
            self.assertFalse(result["credentials_read_from_backups"])
            self.assertNotIn("123", json.dumps(result))
            self.assertNotIn(str(backups), json.dumps(result))

    def test_no_archive_extraction_or_symlink_match(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as archive:
            member = tarfile.TarInfo("data/.storage/midea_ac_lan/123.json")
            member.type = tarfile.SYMTYPE
            member.linkname = "/outside"
            archive.addfile(member)
            add(archive, "../outside", b"synthetic")
        buf.seek(0)
        result = audit.inspect_config_tar(buf, "123")
        self.assertEqual(result["status"], "inspected")
        self.assertFalse(result["matching_cache_path"])
