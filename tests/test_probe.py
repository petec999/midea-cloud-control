"""Probe regressions with synthetic replies; no credentials or network requests."""

import hashlib
import importlib.util
import io
import json
import pathlib
import sys
import types
import unittest
from contextlib import redirect_stdout
from unittest.mock import AsyncMock, patch

TOOLS = pathlib.Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import probe  # Loads the integration modules without Home Assistant.
from _mcc import protocol
from midealocal.exceptions import CloudLoginError
from msmart import crc8
from msmart.device.AC import command as ac

spec = importlib.util.spec_from_file_location("probe_all", TOOLS / "probe-all.py")
probe_all = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe_all)


def state_payload():
    """A minimal synthetic C0 response with known indoor/outdoor temperatures."""
    payload = bytearray(19)
    payload[0] = 0xC0
    payload[1] = 1
    payload[2] = (4 << 5) | 8  # Heat, target 24 C.
    payload[3] = 102  # Auto fan, not RPM.
    payload[11] = 100  # Indoor 25 C.
    payload[12] = 60  # Outdoor 5 C.
    return bytes(payload)


def framed(payload):
    data = bytes([0xAA, 11 + len(payload), 0xAC, 0, 0, 0, 0, 0, 0, 3])
    data += payload + bytes([crc8.calculate(payload)])
    return data + bytes([(-sum(data[1:])) & 0xFF])


def state():
    return ac.Response.construct(framed(state_payload()))


class DiagnosticTransportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.app_key = "unit-test-app"
        self.data_key = "0123456789abcdef"
        root_key = hashlib.md5(self.app_key.encode()).hexdigest()[:16]
        self.cloud = types.SimpleNamespace(
            _access_token=protocol.aes_encrypt(self.data_key, root_key),
            _make_general_data=lambda: {},
            _api_request=AsyncMock(),
        )

    async def read(self, *, vendor_flags=False):
        async def send(command):
            return await probe_all.diagnostic_send(self.cloud, 1, command, self.app_key)

        return await probe_all.probe_command(
            send, ac.GetStateCommand(), ac.StateResponse, probe_all.STATE, 1,
            vendor_flags=vendor_flags)

    def cloud_reply(self, payload):
        return {"reply": protocol.aes_encrypt(
            protocol.wrap_frame(framed(payload)), self.data_key)}

    async def test_real_decoder_accepts_basic_state_and_requests_typed_errors(self):
        self.cloud._api_request.return_value = self.cloud_reply(state_payload())
        result = await self.read(vendor_flags=True)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["values"]["indoor_temperature"], 25)
        self.assertEqual(result["values"]["outdoor_temperature"], 5)
        self.assertIn("vendor_flags", result)
        self.cloud._api_request.assert_awaited_once()
        kwargs = self.cloud._api_request.await_args.kwargs
        self.assertTrue(kwargs["raise_for_error"])
        request = protocol.unwrap_reply(protocol.aes_decrypt(kwargs["data"]["order"], self.data_key))
        self.assertEqual(request[9], 3)  # Expected GetState query header.
        self.assertEqual(request[10], 0x41)

    async def test_empty_api_and_missing_reply_are_distinct(self):
        for reply, expected in ((None, "empty_api_result"), ({}, "missing_reply"),
                                ({"reply": ""}, "missing_reply"),
                                ([], "invalid_api_result"), ({"reply": 123}, "invalid_reply")):
            with self.subTest(expected=expected, reply=reply):
                self.cloud._api_request.reset_mock()
                self.cloud._api_request.return_value = reply
                result = await self.read()
                self.assertEqual(result["status"], expected)
                self.assertEqual(result["values"], {})
                self.cloud._api_request.assert_awaited_once()

    async def test_cloud_error_keeps_only_class_and_numeric_code(self):
        self.cloud._api_request.side_effect = CloudLoginError(3106, "secret-account-and-token")
        result = await self.read()
        self.assertEqual(result, {"status": "cloud_error", "error_type": "CloudLoginError",
                                  "cloud_error_code": 3106, "values": {}})
        self.assertNotIn("secret", json.dumps(result))
        self.cloud._api_request.assert_awaited_once()

    async def test_decoder_failures_are_distinct_from_no_reply(self):
        self.cloud._api_request.return_value = {"reply": "not-hex"}
        result = await self.read()
        self.assertEqual((result["status"], result["stage"]), ("decode_error", "envelope"))
        self.cloud._api_request.return_value = {"reply": protocol.aes_encrypt(
            protocol.wrap_frame(b"\xaa\x01"), self.data_key)}
        result = await self.read()
        self.assertEqual((result["status"], result["stage"]), ("decode_error", "protocol"))

    async def test_unexpected_valid_frame_is_not_basic_state(self):
        self.cloud._api_request.return_value = self.cloud_reply(b"\x99\x01\x02")
        result = await self.read(vendor_flags=True)
        self.assertEqual(result["status"], "unexpected_response")
        self.assertEqual(result["values"], {})
        self.assertNotIn("vendor_flags", result)

    async def test_timeout_is_not_reported_as_device_nonresponse(self):
        self.cloud._api_request.side_effect = TimeoutError()
        result = await self.read()
        self.assertEqual(result["status"], "timeout")


class ProbeRunTests(unittest.IsolatedAsyncioTestCase):
    async def run_probe(self, replies, **overrides):
        args = types.SimpleNamespace(
            user="test@example.invalid", cloud="NetHome Plus", timeout=1, id=None,
            state_only=False, vendor_frames=False, test_eco=False, test_display=False,
            transport_check=False, alternative=False, groups=list(probe_all.GROUPS),
            delay=2,
        )
        vars(args).update(overrides)
        client = types.SimpleNamespace(
            connect=AsyncMock(), list_appliances=AsyncMock(return_value={1: {"name": "Test"}}),
            close=AsyncMock(), _cloud=object(), _app_key="test-app",
        )
        output = io.StringIO()
        send = AsyncMock(side_effect=replies)
        with patch.object(probe, "MideaCloudClient", return_value=client), \
             patch.object(probe_all.getpass, "getpass", return_value="not-a-password"), \
             patch.object(probe_all, "diagnostic_send", send), \
             patch.object(probe_all.asyncio, "sleep", new_callable=AsyncMock), \
             redirect_stdout(output):
            exit_code = await probe_all.run(args)
        client.close.assert_awaited_once()
        return exit_code, json.loads(output.getvalue()), send

    async def test_user_case_failed_final_state_is_inconclusive_and_nonzero(self):
        failures = [probe_all.DiagnosticReadError("empty_api_result") for _ in range(8)]
        exit_code, report, send = await self.run_probe([state(), *failures])
        self.assertEqual(exit_code, 2)
        self.assertEqual(report["status"], "inconclusive")
        self.assertEqual(report["transport_health"], {
            "status": "inconclusive", "initial_state": "ok", "final_state": "empty_api_result"})
        self.assertEqual(set(report["groups"]), {"1", "2", "4", "5", "7", "11"})
        self.assertEqual(send.await_count, 9)
        self.assertTrue(all(isinstance(call.args[2], (
            ac.GetStateCommand, ac.GetGroupDataCommand, ac.GetCapabilitiesCommand))
            for call in send.await_args_list))

    async def test_optional_failures_with_both_controls_ok_remain_separate(self):
        failures = [probe_all.DiagnosticReadError("missing_reply") for _ in range(7)]
        exit_code, report, send = await self.run_probe([state(), *failures, state()])
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["transport_health"]["status"], "controls_passed")
        self.assertEqual(report["groups"]["1"]["status"], "missing_reply")
        self.assertEqual(send.await_count, 9)

    async def test_state_only_checks_response_type(self):
        unexpected = ac.Response.construct(framed(b"\x99\x01\x02"))
        exit_code, report, send = await self.run_probe([unexpected], state_only=True)
        self.assertEqual(exit_code, 2)
        self.assertEqual(report["status"], "unexpected_response")
        self.assertNotIn("vendor_flags", report)
        send.assert_awaited_once()

    async def test_transport_check_also_requires_final_state(self):
        exit_code, report, send = await self.run_probe(
            [state(), state(), probe_all.DiagnosticReadError("empty_api_result"),
             probe_all.DiagnosticReadError("missing_reply")], transport_check=True)
        self.assertEqual(exit_code, 2)
        self.assertEqual(report["status"], "inconclusive")
        self.assertEqual(send.await_count, 4)


class ReportCompatibilityTests(unittest.TestCase):
    def test_existing_no_reply_report_does_not_need_another_device_test(self):
        report = {"state": {"status": "ok"}, "state_after": {"status": "no_reply"}}
        self.assertEqual(probe_all.finish_report(report), 2)
        self.assertEqual(report["status"], "inconclusive")
        self.assertEqual(report["transport_health"]["final_state"], "no_reply")


if __name__ == "__main__":
    unittest.main()
