"""Offline CLI regression tests: bounded reads, saved credentials, safe output."""
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import AsyncMock, patch

from msmart import crc8
from msmart.device.AC import command as ac

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
spec = importlib.util.spec_from_file_location("probe_cloud_new", TOOLS / "probe-cloud-new.py")
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def framed(payload):
    frame = bytes([0xAA, 11 + len(payload), 0xAC, 0, 0, 0, 0, 0, 0, 3])
    frame += payload + bytes([crc8.calculate(payload)])
    return frame + bytes([(-sum(frame[1:])) & 0xFF])


def state():
    body = bytearray(19)
    body[0] = 0xC0
    body[1] = 1
    body[2] = (4 << 5) | 8
    body[3] = 102
    body[11] = 100
    body[12] = 60
    return ac.Response.construct(framed(bytes(body)))


def group1():
    body = bytearray(19)
    body[0] = 0xC1
    body[3] = 1
    body[4] = 45
    body[5] = 50
    body[7] = 6
    body[8] = 230
    body[10:15] = bytes([80, 110, 50, 60, 75])
    return ac.Response.construct(framed(bytes(body)))


def entry(**overrides):
    value = {
        "domain": "midea_cloud_control", "title": "Jaśminowa", "disabled_by": None,
        "data": {"username": "secret@example.invalid", "password": "private-password",
                 "cloud": "NetHome Plus", "appliance_id": 987654321,
                 "appliance_name": "Jaśminowa"},
    }
    for key, replacement in overrides.items():
        if key == "data":
            value["data"].update(replacement)
        else:
            value[key] = replacement
    return value


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / ".storage").mkdir()
        self.path = self.root / ".storage" / "core.config_entries"

    def write(self, entries):
        self.path.write_text(json.dumps({"data": {"entries": entries}}), encoding="utf-8")

    def test_exact_saved_entry_is_read_without_modification(self):
        self.write([entry(), entry(domain="another_integration")])
        before = self.path.read_bytes()
        credentials = probe.load_ha_credentials(self.root, "Jaśminowa", "NetHome Plus")
        self.assertEqual(credentials.account, "secret@example.invalid")
        self.assertEqual(credentials.password, "private-password")
        self.assertEqual(credentials.appliance_id, "987654321")
        self.assertNotIn("secret", repr(credentials))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(sorted(path.name for path in self.path.parent.iterdir()), ["core.config_entries"])

    def test_missing_ambiguous_disabled_and_partial_name_are_rejected(self):
        for entries, name, reason in (
            ([], "Jaśminowa", "ha_entry_missing"),
            ([entry(), entry()], "Jaśminowa", "ha_entry_ambiguous"),
            ([entry(disabled_by="user")], "Jaśminowa", "ha_entry_disabled"),
            ([entry()], "Jaś", "ha_entry_missing"),
        ):
            with self.subTest(reason=reason):
                self.write(entries)
                with self.assertRaises(probe.ConfigurationError) as caught:
                    probe.load_ha_credentials(self.root, name)
                self.assertEqual(caught.exception.code, reason)

    def test_wrong_cloud_missing_credentials_and_invalid_id_are_rejected(self):
        for data, cloud, reason in (
            ({}, "Midea Air", "cloud_mismatch"),
            ({"cloud": "Ariston Clima"}, None, "unsupported_cloud"),
            ({"password": ""}, None, "ha_credentials_missing"),
            ({"appliance_id": True}, None, "invalid_appliance_id"),
            ({"appliance_id": -1}, None, "invalid_appliance_id"),
        ):
            with self.subTest(reason=reason, data=data):
                self.write([entry(data=data)])
                with self.assertRaises(probe.ConfigurationError) as caught:
                    probe.load_ha_credentials(self.root, "Jaśminowa", cloud)
                self.assertEqual(caught.exception.code, reason)

    def test_invalid_or_unreadable_storage_has_no_raw_content_in_error(self):
        for raw in (b'{"password":"dont-display"', b'[]', b'{"data":{"entries":{}}}'):
            with self.subTest(raw=raw):
                self.path.write_bytes(raw)
                with self.assertRaises(probe.ConfigurationError) as caught:
                    probe.load_ha_credentials(self.root)
                self.assertEqual(str(caught.exception), "ha_config_invalid")
        self.path.unlink()
        with self.assertRaises(probe.ConfigurationError) as caught:
            probe.load_ha_credentials(self.root)
        self.assertEqual(str(caught.exception), "ha_config_unreadable")

    def test_saved_device_must_belong_to_account_and_be_ac(self):
        credentials = probe.Credentials("a", "p", "NetHome Plus", "123")
        for devices, reason in (({}, "appliance_not_found"),
                                ({"123": {"type": 0xA1}}, "appliance_not_ac")):
            with self.subTest(reason=reason):
                with self.assertRaises(probe.ConfigurationError) as caught:
                    probe.choose_appliance(devices, credentials)
                self.assertEqual(caught.exception.code, reason)
        self.assertEqual(probe.choose_appliance({"123": {"type": 0xAC}}, credentials), "123")

    def test_interactive_selection_is_exact_and_unambiguous(self):
        credentials = probe.Credentials("a", "p", "NetHome Plus")
        devices = {"1": {"type": 0xAC, "name": "Room"},
                   "2": {"type": 0xAC, "name": "Room extra"}}
        self.assertEqual(probe.choose_appliance(devices, credentials, "Room"), "1")
        with self.assertRaises(probe.ConfigurationError):
            probe.choose_appliance(devices, credentials, "Roo")
        with self.assertRaises(probe.ConfigurationError):
            probe.choose_appliance(devices, credentials)

    def test_no_visible_password_fallback_when_terminal_is_missing(self):
        with patch.object(probe.io, "FileIO", side_effect=OSError("secret text")), \
             patch.object(probe.getpass, "getpass") as password_prompt:
            with self.assertRaises(probe.ConfigurationError) as caught:
                probe.prompt_credentials()
        self.assertEqual(caught.exception.code, "interactive_terminal_required")
        password_prompt.assert_not_called()


class SequenceTests(unittest.IsolatedAsyncioTestCase):
    async def execute(self, replies, *, login_error=None, appliance_list=None, credentials=None):
        client = SimpleNamespace(
            login=AsyncMock(side_effect=login_error),
            list_appliances=AsyncMock(return_value=appliance_list if appliance_list is not None
                                      else {"987654321": {"type": 0xAC, "name": "Jaśminowa"}}),
            send_read=AsyncMock(side_effect=replies), close=AsyncMock(),
        )
        factory_calls = []

        def factory(*args, **kwargs):
            factory_calls.append((args, kwargs))
            return client

        args = SimpleNamespace(ha_config=Path("/config"), device="Jaśminowa", cloud=None,
                               region="global", delay=15, timeout=1)
        credentials = credentials or probe.Credentials(
            "secret@example.invalid", "private-password", "NetHome Plus", "987654321")
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(probe, "load_ha_credentials", return_value=credentials), \
             patch.object(probe.asyncio, "sleep", new_callable=AsyncMock) as sleep, \
             redirect_stdout(stdout), redirect_stderr(stderr):
            exit_code = await probe.run(args, client_factory=factory)
        report = json.loads(stdout.getvalue())
        for sensitive in ("secret@example.invalid", "private-password", "987654321", "Jaśminowa"):
            self.assertNotIn(sensitive, stdout.getvalue() + stderr.getvalue())
        client.close.assert_awaited_once()
        return exit_code, report, client, sleep, factory_calls

    async def test_success_is_exactly_three_read_commands_with_both_controls(self):
        code, report, client, sleep, calls = await self.execute([state(), group1(), state()])
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["transport_health"]["status"], "controls_passed")
        self.assertEqual(report["group1_observation"], "decoded")
        self.assertEqual(report["group1"]["values"]["compressor_frequency"], 45)
        self.assertEqual(report["group1"]["measurement_validation"], "not_performed")
        self.assertEqual(report["state_before"]["values"]["operational_mode"], 4)
        self.assertEqual(report["state_before"]["values"]["fan_speed"], 102)
        self.assertEqual(report["device_reads_attempted"], 3)
        self.assertEqual([type(call.args[1]) for call in client.send_read.await_args_list],
                         [ac.GetStateCommand, ac.GetGroupDataCommand, ac.GetStateCommand])
        self.assertEqual(client.send_read.await_args_list[1].args[1]._group, 1)
        self.assertEqual(sleep.await_count, 2)
        self.assertEqual(calls[0][1]["cloud_name"], "NetHome Plus")
        self.assertEqual(report["region"], "global")
        for key in ("state_before", "group1", "state_after"):
            self.assertTrue(report[key]["started_at"].endswith("+00:00"))

    async def test_failed_initial_control_skips_group_but_checks_final(self):
        code, report, client, sleep, _ = await self.execute([TimeoutError(), state()])
        self.assertEqual(code, 2)
        self.assertEqual(report["status"], "inconclusive")
        self.assertEqual(report["state_before"]["status"], "timeout")
        self.assertEqual(report["group1"]["status"], "skipped_initial_control_failed")
        self.assertEqual(report["state_after"]["status"], "ok")
        self.assertEqual(report["device_reads_attempted"], 2)
        self.assertEqual(client.send_read.await_count, 2)
        self.assertTrue(all(type(call.args[1]) is ac.GetStateCommand
                            for call in client.send_read.await_args_list))
        sleep.assert_awaited_once_with(15)

    async def test_failed_final_control_is_inconclusive_even_with_group_values(self):
        code, report, client, _, _ = await self.execute([state(), group1(), None])
        self.assertEqual(code, 2)
        self.assertEqual(report["status"], "inconclusive")
        self.assertEqual(report["transport_health"]["final_state"], "no_reply")
        self.assertEqual(report["group1_observation"], "decoded")
        self.assertEqual(client.send_read.await_count, 3)

    async def test_optional_failure_does_not_claim_hardware_unsupported(self):
        code, report, client, _, _ = await self.execute([state(), None, state()])
        self.assertEqual(code, 0)
        self.assertEqual(report["group1_observation"], "no_decoded_reply")
        self.assertNotIn("unsupported", json.dumps(report))
        self.assertEqual(client.send_read.await_count, 3)

    async def test_unexpected_classes_fail_both_state_and_group_checks(self):
        code, report, client, _, _ = await self.execute([group1(), state()])
        self.assertEqual(code, 2)
        self.assertEqual(report["state_before"]["status"], "unexpected_response")
        self.assertEqual(client.send_read.await_count, 2)
        _, report, _, _, _ = await self.execute([state(), state(), state()])
        self.assertEqual(report["group1"]["status"], "unexpected_response")

    async def test_login_failure_has_stage_and_no_credential_or_body_output(self):
        error = RuntimeError("secret@example.invalid private-password 987654321 Jaśminowa")
        code, report, client, _, _ = await self.execute([], login_error=error)
        self.assertEqual(code, 2)
        self.assertEqual(report["failure"]["stage"], "login")
        self.assertEqual(report["failure"]["error_type"], "RuntimeError")
        client.login.assert_awaited_once()
        client.list_appliances.assert_not_awaited()
        client.send_read.assert_not_awaited()

    async def test_unmatched_saved_id_stops_before_device_reads(self):
        code, report, client, _, _ = await self.execute(
            [], appliance_list={"1": {"type": 0xAC, "name": "Jaśminowa"}})
        self.assertEqual(code, 2)
        self.assertEqual(report["failure"]["reason"], "appliance_not_found")
        client.send_read.assert_not_awaited()


class SanitizationTests(unittest.TestCase):
    def test_error_details_keep_only_fixed_strings_and_numeric_codes(self):
        error = RuntimeError("password from cloud response")
        error.details = {"status": "cloud_error", "stage": "relay", "cloud_error_code": 3176,
                         "http_status": 200, "message": "secret", "token": "secret",
                         "error_type": "secret"}
        result = probe.safe_error(error, "group1")
        self.assertEqual(result["cloud_error_code"], 3176)
        self.assertEqual(result["transport_stage"], "relay")
        self.assertNotIn("secret", json.dumps(result))
        error.details = {"status": "private-token", "stage": "private-account",
                         "cloud_error_code": "private-password", "http_status": True}
        result = probe.safe_error(error, "group1")
        self.assertEqual(result["status"], "failed")
        self.assertNotIn("transport_stage", result)
        self.assertNotIn("cloud_error_code", result)
        self.assertNotIn("private", json.dumps(result))

    def test_arbitrary_strings_objects_and_nonfinite_values_are_never_reported(self):
        response = SimpleNamespace(indoor_temperature=float("nan"),
                                   outdoor_temperature="token-value", fan_speed=object(),
                                   power_on=True, target_temperature=22.5)
        result = probe.numeric_values(response, probe.STATE_FIELDS)
        self.assertIsNone(result["indoor_temperature"])
        self.assertIsNone(result["outdoor_temperature"])
        self.assertIsNone(result["fan_speed"])
        self.assertEqual(result["target_temperature"], 22.5)
        self.assertTrue(result["power_on"])
        json.dumps(result, allow_nan=False)

    def test_parser_exposes_no_password_token_write_or_server_override(self):
        parser = probe.make_parser()
        flags = {flag for action in parser._actions for flag in action.option_strings}
        for forbidden in ("--password", "--token", "--on", "--off", "--temp", "--server"):
            self.assertNotIn(forbidden, flags)
        self.assertEqual(parser.parse_args([]).region, "global")


if __name__ == "__main__":
    unittest.main()
