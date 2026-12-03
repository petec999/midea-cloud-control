"""Guarded source-audit installer tests with local files only."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

repo = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "q18_audit_installer", repo / "tools/install-q18-lua-audit.py"
)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "integration"
        self.root.mkdir()
        self.backups = self.root.parent / "backups"
        self.source = repo / "custom_components/midea_cloud_control"
        self.baseline = {}
        for filename, edits in (
            ("client.py", installer.CLIENT_EDITS),
            ("__init__.py", installer.INIT_EDITS),
            ("services.yaml", ((installer.SERVICE_ANCHOR, installer.SERVICE_INSERT),)),
        ):
            text = (self.source / filename).read_text()
            for before, after in reversed(edits):
                self.assertEqual(text.count(after), 1)
                text = text.replace(after, before, 1)
            text += "\n# LOCAL CUSTOMIZATION MUST BE PRESERVED\n"
            self.baseline[filename] = text.encode()
            (self.root / filename).write_bytes(self.baseline[filename])
        for filename in ("q18_read.py", "q18_lua_metadata.py"):
            (self.root / filename).write_bytes((self.source / filename).read_bytes())

    def test_preflight_is_read_only(self):
        changes = installer.plan(self.root)
        self.assertEqual(set(changes), set(installer.FILES))
        for name, old in self.baseline.items():
            self.assertEqual((self.root / name).read_bytes(), old)
        self.assertFalse((self.root / "q18_lua_audit.py").exists())

    def test_apply_and_repeat(self):
        metadata = (self.root / "q18_lua_metadata.py").read_bytes()
        changes = installer.plan(self.root)
        check = Mock()
        backup = installer.apply(self.root, self.backups, changes, check)
        check.assert_called_once_with()
        for name, old in self.baseline.items():
            self.assertEqual((backup / name).read_bytes(), old)
            self.assertIn(b"# LOCAL CUSTOMIZATION MUST BE PRESERVED", (self.root / name).read_bytes())
            self.assertEqual((backup / name).stat().st_mode & 0o777, 0o600)
        self.assertTrue((backup / "q18_lua_audit.py.absent").exists())
        self.assertEqual((self.root / "q18_lua_metadata.py").read_bytes(), metadata)
        self.assertEqual((self.root / "q18_lua_audit.py").read_bytes(),
                         (self.source / "q18_lua_audit.py").read_bytes())
        self.assertEqual(installer.plan(self.root), {})

    def test_refuses_missing_or_changed_metadata_helper(self):
        path = self.root / "q18_lua_metadata.py"
        path.unlink()
        with self.assertRaisesRegex(ValueError, "prerequisite"):
            installer.plan(self.root)
        path.write_text("# different helper")
        with self.assertRaisesRegex(ValueError, "prerequisite"):
            installer.plan(self.root)

    def test_refuses_changed_local_anchor(self):
        p = self.root / "client.py"
        p.write_text(p.read_text().replace('            if mode == LUA_METADATA_MODE:\n',
                                          '            if mode == "different":\n'))
        with self.assertRaisesRegex(ValueError, "Unexpected local source"):
            installer.plan(self.root)
        self.assertFalse((self.root / "q18_lua_audit.py").exists())

    def test_rolls_back_configuration_failure(self):
        changes = installer.plan(self.root)
        with self.assertRaisesRegex(RuntimeError, "config failed"):
            installer.apply(self.root, self.backups, changes,
                            Mock(side_effect=RuntimeError("config failed")))
        for name, old in self.baseline.items():
            self.assertEqual((self.root / name).read_bytes(), old)
        self.assertFalse((self.root / "q18_lua_audit.py").exists())

    def test_refuses_unrelated_audit_helper(self):
        (self.root / "q18_lua_audit.py").write_text("# unrelated")
        with self.assertRaisesRegex(ValueError, "Different source audit"):
            installer.plan(self.root)

    def test_refuses_concurrent_change_before_writing(self):
        changes = installer.plan(self.root)
        p = self.root / "__init__.py"
        p.write_bytes(p.read_bytes() + b"\n# concurrent edit\n")
        check = Mock()
        with self.assertRaisesRegex(ValueError, "changed before backup"):
            installer.apply(self.root, self.backups, changes, check)
        check.assert_not_called()
        self.assertEqual((self.root / "client.py").read_bytes(), self.baseline["client.py"])


if __name__ == "__main__":
    unittest.main()
