"""Offline checks for the local diagnostic launcher; never contacts an account."""
import importlib.util
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch


PATH = Path(__file__).resolve().parents[1] / "tools" / "run-cloud-new-probe.py"
spec = importlib.util.spec_from_file_location("cloud_probe_launcher", PATH)
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)


class CloudProbeLauncherTests(unittest.TestCase):
    def test_report_is_private_complete_and_preserves_previous_reports(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            report = {"status": "inconclusive", "state_after": {"status": "timeout"}}
            first = launcher.save_report(folder, report)
            second = launcher.save_report(folder, {"status": "completed"})
            self.assertNotEqual(first, second)
            self.assertEqual(json.loads(first.read_text()), report)
            self.assertEqual(stat.S_IMODE(first.stat().st_mode), 0o600)
            self.assertEqual(len(list(folder.iterdir())), 2)

    def test_invalid_source_revision_is_rejected_before_download(self):
        with tempfile.TemporaryDirectory() as name, patch.object(launcher, "urlopen") as fetch:
            for revision in ("main", "../private", "a" * 39, "z" * 40):
                with self.assertRaises(launcher.LauncherError):
                    launcher.download_sources(Path(name), revision)
            fetch.assert_not_called()

    def test_missing_ha_configuration_does_not_create_workspace_or_download(self):
        with tempfile.TemporaryDirectory() as name, patch.object(launcher, "urlopen") as fetch:
            result = launcher.main(["--revision", "a" * 40, "--ha-config", name])
            self.assertEqual(result, 1)
            self.assertEqual(list(Path(name).iterdir()), [])
            fetch.assert_not_called()

    def test_directory_symlink_is_rejected_without_changing_target_permissions(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            target = root / "elsewhere"
            target.mkdir(mode=0o755)
            link = root / "diagnostics"
            link.symlink_to(target, target_is_directory=True)
            before = stat.S_IMODE(target.stat().st_mode)
            with self.assertRaises(launcher.LauncherError):
                launcher.private_directory(link)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), before)

    def test_download_errors_do_not_echo_arbitrary_exception_messages(self):
        secret = "not-a-real-user-secret"
        with tempfile.TemporaryDirectory() as name, patch.object(
            launcher, "urlopen", side_effect=ValueError(secret)
        ):
            with self.assertRaises(launcher.LauncherError) as caught:
                launcher.download_sources(Path(name), "a" * 40)
            self.assertNotIn(secret, str(caught.exception))
            self.assertIn("ValueError", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
