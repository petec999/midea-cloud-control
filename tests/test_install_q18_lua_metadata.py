"""Offline installer tests. No HA, cloud, or appliance is contacted."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

repo = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "q18_metadata_installer", repo / "tools/install-q18-lua-metadata.py"
)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)
audit_spec = importlib.util.spec_from_file_location(
    "q18_audit_installer", repo / "tools/install-q18-lua-audit.py"
)
audit_installer = importlib.util.module_from_spec(audit_spec)
audit_spec.loader.exec_module(audit_installer)


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "integration"
        self.root.mkdir()
        self.backups = self.root.parent / "backups"
        self.source = repo / "custom_components/midea_cloud_control"
        self.baseline = {}
        # Reconstruct the prior revision from the new branch's actual source.
        # This also detects drift between the installer and tracked source.
        for filename, edits in (
            ("client.py", installer.CLIENT_EDITS),
            ("__init__.py", installer.INIT_EDITS),
            ("services.yaml", ((installer.SERVICE_ANCHOR, installer.SERVICE_INSERT),)),
        ):
            text = (self.source / filename).read_text()
            subsequent_edits = {
                "client.py": audit_installer.CLIENT_EDITS,
                "__init__.py": audit_installer.INIT_EDITS,
                "services.yaml": ((audit_installer.SERVICE_ANCHOR, audit_installer.SERVICE_INSERT),),
            }[filename]
            # Reconstruct the previously released metadata patch baseline.
            for before, after in reversed(subsequent_edits):
                self.assertEqual(text.count(after), 1)
                text = text.replace(after, before, 1)
            for before, after in reversed(edits):
                self.assertEqual(text.count(after), 1)
                text = text.replace(after, before, 1)
            text += "\n# LOCAL CUSTOMIZATION MUST BE PRESERVED\n"
            self.baseline[filename] = text.encode()
            (self.root / filename).write_bytes(self.baseline[filename])
        (self.root / "q18_read.py").write_text("# existing diagnostic\n")

    def test_preflight_is_read_only(self):
        changes = installer.plan(self.root)
        self.assertEqual(set(changes), set(installer.FILES))
        for name, old in self.baseline.items():
            self.assertEqual((self.root / name).read_bytes(), old)
        self.assertFalse((self.root / "q18_lua_metadata.py").exists())
        self.assertFalse(self.backups.exists())

    def test_apply_preserves_local_changes_and_creates_private_backup(self):
        changes = installer.plan(self.root)
        check = Mock()
        backup = installer.apply(self.root, self.backups, changes, check)
        check.assert_called_once_with()
        for name, old in self.baseline.items():
            self.assertEqual((backup / name).read_bytes(), old)
            self.assertIn(b"# LOCAL CUSTOMIZATION MUST BE PRESERVED", (self.root / name).read_bytes())
            self.assertEqual((backup / name).stat().st_mode & 0o777, 0o600)
        self.assertTrue((backup / "q18_lua_metadata.py.absent").exists())
        self.assertEqual(
            (self.root / "q18_lua_metadata.py").read_bytes(),
            (self.source / "q18_lua_metadata.py").read_bytes(),
        )
        self.assertEqual(installer.plan(self.root), {})
        self.assertIsNone(installer.apply(self.root, self.backups, {}, check))
        check.assert_called_once_with()

    def test_refuses_missing_prerequisite(self):
        (self.root / "q18_read.py").unlink()
        with self.assertRaisesRegex(ValueError, "prerequisite"):
            installer.plan(self.root)

    def test_refuses_unrecognized_source(self):
        path = self.root / "client.py"
        path.write_text(path.read_text().replace('if mode not in ("state", "group1", *MODES):',
                                                  'if mode not in MODES:'))
        with self.assertRaisesRegex(ValueError, "Unexpected local source"):
            installer.plan(self.root)
        self.assertFalse((self.root / "q18_lua_metadata.py").exists())

    def test_refuses_different_helper(self):
        (self.root / "q18_lua_metadata.py").write_text("# unrelated helper\n")
        with self.assertRaisesRegex(ValueError, "Different metadata module"):
            installer.plan(self.root)

    def test_failed_configuration_check_rolls_back(self):
        changes = installer.plan(self.root)
        with self.assertRaisesRegex(RuntimeError, "mock config failure"):
            installer.apply(self.root, self.backups, changes,
                            Mock(side_effect=RuntimeError("mock config failure")))
        for name, old in self.baseline.items():
            self.assertEqual((self.root / name).read_bytes(), old)
        self.assertFalse((self.root / "q18_lua_metadata.py").exists())

    def test_refuses_concurrent_change_before_writing(self):
        changes = installer.plan(self.root)
        p = self.root / "__init__.py"
        p.write_bytes(p.read_bytes() + b"\n# concurrent edit\n")
        check = Mock()
        with self.assertRaisesRegex(ValueError, "changed before backup"):
            installer.apply(self.root, self.backups, changes, check)
        check.assert_not_called()
        self.assertEqual((self.root / "client.py").read_bytes(), self.baseline["client.py"])
        self.assertIn(b"# concurrent edit", p.read_bytes())


if __name__ == "__main__":
    unittest.main()
