"""Offline installer regression tests; never touch Home Assistant or secrets."""
import importlib.util
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "install-shared-session-diagnostic.py"
spec = importlib.util.spec_from_file_location("shared_session_installer", SCRIPT)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)

CLIENT = '''from __future__ import annotations
from typing import Any
from .protocol import transparent_send
class CloudError(Exception): pass
class MideaCloudClient:
    async def _send(self, appliance_id, command): pass
    async def _query_locked(self, appliance_id): pass
    # LOCAL C0 PATCH - preserve
    async def _confirm_locked(self, appliance_id, expected): pass
'''
INIT = '''from __future__ import annotations
from .coordinator import MideaCloudCoordinator
class HomeAssistant: pass
class ConfigEntry: pass
class ServiceCall: pass
DOMAIN = "midea_cloud_control"
class CloudError(Exception): pass

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry):
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await something()

async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry):
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return True
'''

class InstallerTests(unittest.TestCase):
    def test_inserts_only_expected_fragments_and_preserves_c0(self):
        client, init = installer.transform(CLIENT, INIT)
        self.assertIn("# LOCAL C0 PATCH - preserve", client)
        self.assertIn("async def diagnostic_read(", client)
        self.assertIn("GetGroupDataCommand(1)", client)
        self.assertIn("supports_response=SupportsResponse.ONLY", init)
        self.assertIn("async def async_unload_entry", init)
        self.assertIn("await something()", init)

    def test_idempotence_fails_closed(self):
        client, init = installer.transform(CLIENT, INIT)
        with self.assertRaises(ValueError):
            installer.transform(client, init)

    def test_ambiguous_local_anchor_fails_closed(self):
        with self.assertRaises(ValueError):
            installer.transform(CLIENT.replace(
                "    async def _confirm_locked(self, appliance_id, expected): pass",
                "    async def _confirm_locked(self, appliance_id, expected): pass\\n"
                "    async def _confirm_locked(self, appliance_id, expected): pass"), INIT)

    def test_dry_run_never_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "midea_cloud_control"
            root.mkdir()
            (root / "client.py").write_text(CLIENT)
            (root / "__init__.py").write_text(INIT)
            with patch.object(installer, "ROOT", root), patch.object(
                    installer, "BACKUP_ROOT", Path(tmp) / "backup"):
                installer.install(False)
            self.assertEqual((root / "client.py").read_text(), CLIENT)
            self.assertFalse((Path(tmp) / "backup").exists())

    def test_apply_preserves_c0_and_backs_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "midea_cloud_control"
            root.mkdir()
            (root / "client.py").write_text(CLIENT)
            (root / "__init__.py").write_text(INIT)
            backup = Path(tmp) / "backup"
            mock_check = types.SimpleNamespace(returncode=0)
            with patch.object(installer, "ROOT", root), patch.object(
                    installer, "BACKUP_ROOT", backup), patch.object(
                    installer.subprocess, "run", return_value=mock_check):
                installer.install(True)
            self.assertIn("# LOCAL C0 PATCH - preserve", (root / "client.py").read_text())
            self.assertEqual(next(backup.iterdir()).joinpath("client.py").read_text(), CLIENT)

    def test_failed_config_check_rolls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "midea_cloud_control"
            root.mkdir()
            (root / "client.py").write_text(CLIENT)
            (root / "__init__.py").write_text(INIT)
            mock_check = types.SimpleNamespace(returncode=1)
            with patch.object(installer, "ROOT", root), patch.object(
                    installer, "BACKUP_ROOT", Path(tmp) / "backup"), patch.object(
                    installer.subprocess, "run", return_value=mock_check):
                with self.assertRaises(RuntimeError):
                    installer.install(True)
            self.assertEqual((root / "client.py").read_text(), CLIENT)
            self.assertEqual((root / "__init__.py").read_text(), INIT)


if __name__ == "__main__":
    unittest.main()
