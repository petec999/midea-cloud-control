"""Verify the single-file upgrade with the pinned previous installer payload."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

repo = Path(__file__).resolve().parents[1]
def load(name, file):
    spec = importlib.util.spec_from_file_location(name, repo / "tools" / file)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj

old = load("previous_lua_installer", "install-q18-lua-audit.py")
upgrade = load("lua_reference_upgrade", "upgrade-q18-lua-reference-audit.py")


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "integration"
        self.root.mkdir()
        self.backups = self.root.parent / "backups"
        self.source = repo / "custom_components/midea_cloud_control"
        self.initial = {}
        for name in ("client.py", "__init__.py", "services.yaml", "q18_lua_metadata.py"):
            data = (self.source / name).read_bytes()
            self.initial[name] = data
            (self.root / name).write_bytes(data)
        self.previous = old.MODULE.encode()
        self.path = self.root / upgrade.FILENAME
        self.path.write_bytes(self.previous)

    def test_pinned_payload_and_dry_run(self):
        self.assertEqual(upgrade.blob(self.previous), upgrade.OLD_BLOB)
        self.assertEqual(upgrade.MODULE.encode(),
                         (self.source / upgrade.FILENAME).read_bytes())
        self.assertEqual(set(upgrade.plan(self.root)), {upgrade.FILENAME})
        self.assertEqual(self.path.read_bytes(), self.previous)
        self.assertFalse(self.backups.exists())

    def test_only_helper_changed_and_idempotent(self):
        check = Mock()
        backup = upgrade.apply(self.root, self.backups, upgrade.plan(self.root), check)
        check.assert_called_once_with()
        self.assertEqual((backup / upgrade.FILENAME).read_bytes(), self.previous)
        self.assertEqual(self.path.read_bytes(), upgrade.MODULE.encode())
        self.assertEqual(upgrade.plan(self.root), {})
        for name, data in self.initial.items():
            self.assertEqual((self.root / name).read_bytes(), data)

    def test_changed_helper_rejected(self):
        self.path.write_bytes(b"# local modification")
        with self.assertRaisesRegex(ValueError, "Unexpected audit helper"):
            upgrade.plan(self.root)

    def test_failed_check_rolls_back(self):
        with self.assertRaisesRegex(RuntimeError, "mock failed check"):
            upgrade.apply(self.root, self.backups, upgrade.plan(self.root),
                          Mock(side_effect=RuntimeError("mock failed check")))
        self.assertEqual(self.path.read_bytes(), self.previous)

    def test_missing_prerequisite_rejected(self):
        (self.root / "q18_lua_metadata.py").unlink()
        with self.assertRaisesRegex(ValueError, "prerequisite"):
            upgrade.plan(self.root)


if __name__ == "__main__":
    unittest.main()
