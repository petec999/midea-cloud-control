"""Offline report publication checks; no device or real HA requests."""
from contextlib import redirect_stderr
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError


PATH = Path(__file__).resolve().parents[1] / "tools" / "cloud_report_publication.py"
spec = importlib.util.spec_from_file_location("cloud_report_publication_tests", PATH)
publisher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publisher)


def report():
    return {
        "schema_version": 1, "transport": "cloud_new_cbc", "read_only": True,
        "region": "global", "cloud": "NetHome Plus", "delay_seconds": 15,
        "timeout_seconds": 20, "requested_groups": [1],
        "request_plan": ["state_before", "group1", "state_after"],
        "device_reads_attempted": 3,
        "started_at": "2026-12-01T10:00:00+00:00", "finished_at": "2026-12-01T10:00:31+00:00",
        "state_before": {"status": "ok", "values": {"power_on": True}},
        "group1": {"status": "missing_reply", "values": {}, "stage": "group1",
                   "transport_stage": "reply", "error_type": "NewCloudError",
                   "measurement_validation": "not_performed"},
        "state_after": {"status": "ok", "values": {"power_on": True}},
        "status": "completed",
        "transport_health": {"status": "controls_passed", "initial_state": "ok", "final_state": "ok"},
        "group1_observation": "no_decoded_reply",
        "library_versions": {"msmart-ng": "2026.11.1", "aiohttp": "3.14.5", "pycryptodome": "4.7.0"},
        "source_revision": "a" * 40,
    }


class Response(io.BytesIO):
    status = 201


class PublicationTests(unittest.TestCase):
    def test_posts_only_fixed_entity_with_local_token_and_no_proxy(self):
        source = report()
        body = {"entity_id": publisher.ENTITY_ID, "state": "completed", "attributes": {"report": source}}
        opener = Mock()
        opener.open.return_value = Response(json.dumps(body).encode())
        with patch.dict(os.environ, {"SUPERVISOR_TOKEN": "private-test-token", "http_proxy": "http://wrong.invalid"}), \
             patch.object(publisher, "build_opener", return_value=opener) as factory:
            publisher.publish_report(source)
        self.assertEqual(source, report())
        self.assertEqual(factory.call_args.args[0].proxies, {})
        self.assertIsInstance(factory.call_args.args[1], publisher._NoRedirect)
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "http://supervisor/core/api/states/sensor.midea_cloud_probe")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"), "Bearer private-test-token")
        self.assertNotIn("private-test-token", request.data.decode())
        self.assertEqual(json.loads(request.data)["attributes"]["report"], source)
        self.assertEqual(opener.open.call_args.kwargs["timeout"], 15)

    def test_secret_fields_and_string_measurements_fail_before_network(self):
        cases = []
        item = report(); item["password"] = "private"; cases.append(item)
        item = report(); item["group1"]["values"]["compressor_frequency"] = "private-token"; cases.append(item)
        item = report(); item["group1"]["message"] = "private"; cases.append(item)
        item = report(); item["transport_health"]["token"] = "private"; cases.append(item)
        item = report(); item["region"] = "https://secret.invalid"; cases.append(item)
        item = report(); item["group1"]["values"]["compressor_frequency"] = float("nan"); cases.append(item)
        with patch.object(publisher, "build_opener") as factory:
            for value in cases:
                with self.subTest(value=value), self.assertRaises(publisher.PublicationError) as caught:
                    publisher.publish_report(value)
                self.assertEqual(caught.exception.code, "invalid_report")
            factory.assert_not_called()

    def test_unknown_exception_name_is_removed_without_mutating_report(self):
        value = report()
        value["group1"]["error_type"] = "private-secret@example.invalid"
        sanitized = publisher.validate_report(value)
        self.assertEqual(sanitized["group1"]["error_type"], "OtherError")
        self.assertEqual(value["group1"]["error_type"], "private-secret@example.invalid")

    def test_missing_local_token_does_not_make_request(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(publisher, "build_opener") as factory:
            with self.assertRaises(publisher.PublicationError) as caught:
                publisher.publish_report(report())
            self.assertEqual(caught.exception.code, "supervisor_token_missing")
            factory.assert_not_called()

    def test_redirect_is_rejected_without_forwarding_credentials(self):
        with self.assertRaises(publisher.PublicationError) as caught:
            publisher._NoRedirect().redirect_request(None, None, 307, "private", {}, "https://wrong.invalid")
        self.assertEqual(caught.exception.code, "redirect_rejected")
        self.assertNotIn("wrong", str(caught.exception))

    def test_http_and_connection_errors_do_not_echo_secret_messages(self):
        errors = [HTTPError(publisher.ENDPOINT, 401, "private-token", {}, None), RuntimeError("private-token")]
        for error in errors:
            with self.subTest(error=type(error).__name__), patch.dict(os.environ, {"SUPERVISOR_TOKEN": "private-token"}), \
                 patch.object(publisher, "build_opener") as factory:
                factory.return_value.open.side_effect = error
                with self.assertRaises(publisher.PublicationError) as caught:
                    publisher.publish_report(report())
                self.assertNotIn("private-token", str(caught.exception))
                self.assertNotIn("supervisor/core", str(caught.exception))

    def test_api_must_confirm_correct_entity_and_report(self):
        with patch.dict(os.environ, {"SUPERVISOR_TOKEN": "private-token"}), \
             patch.object(publisher, "build_opener") as factory:
            factory.return_value.open.return_value = Response(b'{"entity_id":"sensor.wrong","state":"completed"}')
            with self.assertRaises(publisher.PublicationError) as caught:
                publisher.publish_report(report())
            self.assertEqual(caught.exception.code, "invalid_response")

    def test_failure_verdict_cannot_be_relabelled_as_completed(self):
        value = report()
        value["state_after"] = {"status": "timeout", "values": {}}
        with self.assertRaises(publisher.PublicationError):
            publisher.validate_report(value)


class LocalReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.folder = self.root / "midea-diagnostics" / "reports"
        self.folder.mkdir(parents=True)

    def write(self, name, value=None):
        path = self.folder / name
        path.write_text(json.dumps(report() if value is None else value))
        return path

    def test_selects_newest_named_report_and_ignores_unrelated_files(self):
        older = report(); older["source_revision"] = "b" * 40
        self.write("cloud-new-20261201T100000.000000Z.json", older)
        newest = self.write("cloud-new-20261201T110000.000000Z.json")
        self.write("latest.json", {"password": "not-a-report"})
        before = newest.read_bytes()
        selected = publisher.load_latest_report(self.root)
        self.assertEqual(selected["source_revision"], "a" * 40)
        self.assertEqual(newest.read_bytes(), before)

    def test_bad_latest_report_does_not_fall_back_to_stale_file(self):
        self.write("cloud-new-20261201T100000.000000Z.json")
        self.write("cloud-new-20261201T110000.000000Z.json", {"password": "private"})
        with self.assertRaises(publisher.PublicationError) as caught:
            publisher.load_latest_report(self.root)
        self.assertEqual(caught.exception.code, "invalid_report")

    def test_symlink_report_is_not_followed(self):
        target = self.root / "unrelated.json"
        target.write_text('{"password":"private"}')
        (self.folder / "cloud-new-20261201T110000.000000Z.json").symlink_to(target)
        with self.assertRaises(publisher.PublicationError) as caught:
            publisher.load_latest_report(self.root)
        self.assertEqual(caught.exception.code, "unsafe_path")

    def test_oversize_file_and_missing_reports_are_clear(self):
        with self.assertRaises(publisher.PublicationError) as caught:
            publisher.load_latest_report(self.root)
        self.assertEqual(caught.exception.code, "report_missing")
        path = self.folder / "cloud-new-20261201T110000.000000Z.json"
        path.write_bytes(b" " * (publisher.MAX_REPORT_BYTES + 1))
        with self.assertRaises(publisher.PublicationError) as caught:
            publisher.load_latest_report(self.root)
        self.assertEqual(caught.exception.code, "report_too_large")

    def test_cli_failure_stays_local_and_does_not_print_file_content(self):
        self.write("cloud-new-20261201T110000.000000Z.json", {"password": "private-secret"})
        output = io.StringIO()
        with redirect_stderr(output), patch.object(publisher, "build_opener") as factory:
            result = publisher.main(["--ha-config", str(self.root)])
            factory.assert_not_called()
        self.assertEqual(result, 1)
        self.assertNotIn("private-secret", output.getvalue())


if __name__ == "__main__":
    unittest.main()
