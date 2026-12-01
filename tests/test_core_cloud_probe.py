"""Bounded Core-worker tests with real encoders and mocked network clients."""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from msmart import crc8
from msmart.device.AC import command as ac


TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import cloud_new_transport as transport
from cloud_new_transport import KnownReadCommand, NewCloudError

spec = importlib.util.spec_from_file_location("core_cloud_probe", TOOLS / "core-cloud-probe.py")
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)


def response(group=False, protocol_version=0):
    body = bytearray(19)
    if group == 4:
        body[0], body[3] = 0xC1, 0x44
        body[4:8] = bytes([0, 0, 1, 44])
        body[12:16] = bytes([0, 0, 0, 10])
        body[16:19] = bytes([0, 12, 34])
    elif group:
        body[0], body[3], body[4], body[5] = 0xC1, 1, 45, 50
        body[7], body[8] = 6, 230
        body[10:15] = bytes([80, 110, 50, 60, 75])
    else:
        body[0], body[1], body[2], body[3] = 0xC0, 1, (4 << 5) | 8, 102
        body[11], body[12] = 100, 60
    frame = bytes([0xAA, 11 + len(body), 0xAC, 0, 0, 0, 0, 0, protocol_version, 3])
    frame += body + bytes([crc8.calculate(body)])
    frame += bytes([(-sum(frame[1:])) & 255])
    return transport._decode_response(frame)


def metadata_response(query, protocol_version=0, energy_enum=1):
    if query == 'appliance_info':
        body = b'PRIVATE-SERIAL-DO-NOT-REPORT'
        frame = bytes([0xAA, 10 + len(body), 0xAC, 0, 0, 0, 0, 0, protocol_version, 0xA0]) + body
        frame += bytes([(-sum(frame[1:])) & 255])
        return transport._decode_response(frame, expected_variant='appliance_info')
    body = bytes([0xB5, 1, 0x16, 0x02, 1, energy_enum, 0, 1])
    frame = bytes([0xAA, 11 + len(body), 0xAC, 0, 0, 0, 0, 0, protocol_version, 3])
    frame += body + bytes([crc8.calculate(body)])
    frame += bytes([(-sum(frame[1:])) & 255])
    return transport._decode_response(frame)


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "midea-diagnostics").mkdir()
        (self.root / ".storage").mkdir()
        self.config = self.root / ".storage" / "core.config_entries"
        self.config.write_text(json.dumps({"data": {"entries": [{
            "domain": "midea_cloud_control", "title": "Jaśminowa", "disabled_by": None,
            "data": {"username": "private-account@example.invalid", "password": "private-password",
                     "cloud": "NetHome Plus", "appliance_id": 987654321,
                     "appliance_name": "Jaśminowa"},
        }]}}))
        self.config_before = self.config.read_bytes()
        self.client = SimpleNamespace(
            login=AsyncMock(), close=AsyncMock(),
            list_appliances=AsyncMock(return_value={
                "987654321": {"type": 0xAC, "name": "Jaśminowa", "online": True},
            }),
            send_read=AsyncMock(side_effect=[response(), response(), response()]),
        )
        self.factory = Mock(return_value=self.client)

    async def execute(self, mode):
        with patch.object(worker.asyncio, "sleep", new_callable=AsyncMock) as sleep:
            report = await worker.run(mode, config_dir=self.root, client_factory=self.factory)
        self.assertEqual(self.config.read_bytes(), self.config_before)
        serialized = json.dumps(report)
        for value in ("private-account", "private-password", "987654321", "Jaśminowa"):
            self.assertNotIn(value, serialized)
        return report, sleep

    async def test_short_baseline_has_three_true_state_labels_and_no_group(self):
        report, sleep = await self.execute("baseline_short")
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["requested_sequence"], ["state_before", "state_middle", "state_after"])
        self.assertEqual([item["query"] for item in report["results"]], ["state"] * 3)
        self.assertEqual(report["state_reads"], {"planned": 3, "attempted": 3, "successful": 3})
        self.assertEqual(report["baseline_stability"], "stable")
        self.assertNotIn("group1_observation", report)
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [2, 2])
        self.assertTrue(all(type(call.args[1]) is ac.GetStateCommand
                            for call in self.client.send_read.await_args_list))
        self.client.login.assert_awaited_once()
        self.client.close.assert_awaited_once()
        self.assertEqual(set(report["library_versions"]), {"msmart-ng", "aiohttp", "pycryptodome"})

    async def test_long_baseline_uses_fifteen_second_gaps(self):
        report, sleep = await self.execute("baseline_long")
        self.assertEqual(report["status"], "completed")
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [15, 15])
        self.assertEqual(report["device_reads_attempted"], 3)

    async def test_group_one_sequence_is_exact_and_read_only(self):
        self.client.send_read.side_effect = [response(), response(True), response()]
        report, _ = await self.execute("group1")
        commands = [call.args[1] for call in self.client.send_read.await_args_list]
        self.assertEqual([type(command) for command in commands],
                         [ac.GetStateCommand, ac.GetGroupDataCommand, ac.GetStateCommand])
        self.assertEqual(commands[1]._group, 1)
        self.assertEqual(report["group1_observation"], "decoded")
        self.assertEqual(report["transport_controls"]["status"], "controls_passed")
        self.assertEqual(report["results"][1]["measurement_validation"], "not_performed")

    async def test_comparison_modes_have_default_controls_and_one_allowlisted_middle(self):
        for variant in ('state_lua', 'group1_compact', 'group4_lua', 'group4_compact'):
            query = worker.COMPARISON_VARIANTS[variant]
            with self.subTest(variant=variant):
                self.client.send_read.reset_mock()
                middle = response(4 if query == 'group4' else query == 'group1')
                self.client.send_read.side_effect = [response(), middle, response()]
                report, sleep = await self.execute(variant)
                commands = [call.args[1] for call in self.client.send_read.await_args_list]
                self.assertEqual([type(command) for command in commands],
                                 [ac.GetStateCommand, KnownReadCommand, ac.GetStateCommand])
                self.assertEqual(commands[1].variant, variant)
                self.assertEqual(report['query_variant'], variant)
                self.assertEqual(report['source_shape'], commands[1].source_shape)
                self.assertEqual(report['request_length'], commands[1].request_length)
                self.assertEqual(report['requested_sequence'], ['state_before', variant, 'state_after'])
                self.assertEqual([row['query_variant'] for row in report['results']],
                                 ['state_default', variant, 'state_default'])
                self.assertEqual(report['results'][1]['query'], query)
                count = 3 if variant == 'state_lua' else 2
                self.assertEqual(report['state_reads'], {'planned': count, 'attempted': count, 'successful': count})
                self.assertEqual(report['transport_controls']['status'], 'controls_passed')
                self.assertEqual(report['middle_status'], 'ok')
                self.assertEqual(report['comparison_observation'], 'decoded')
                self.assertNotIn('baseline_stability', report)
                self.assertEqual([call.args[0] for call in sleep.await_args_list], [2, 2])

    async def test_group_four_reports_only_raw_selected_values_without_physical_units(self):
        for variant in ('group4_lua', 'group4_compact'):
            with self.subTest(variant=variant):
                self.client.send_read.side_effect = [response(), response(4), response()]
                report, _ = await self.execute(variant)
                result = report['results'][1]
                self.assertEqual(result['measurement_validation'], 'not_performed')
                self.assertEqual(result['units'], 'unverified')
                self.assertEqual(result['values'], {
                    'total_energy_bytes_be': [0, 0, 1, 44], 'total_energy_raw_be32': 300,
                    'current_energy_bytes_be': [0, 0, 0, 10], 'current_energy_raw_be32': 10,
                    'power_bytes_be': [0, 12, 34], 'power_raw_be24': 3106,
                })
                self.assertNotIn('W', json.dumps(result))
                self.assertNotIn('kWh', json.dumps(result))

    async def test_middle_lua_failure_remains_separate_from_successful_transport_controls(self):
        self.client.send_read.side_effect = [response(), None, response()]
        report, _ = await self.execute('state_lua')
        self.assertEqual(report['status'], 'completed')
        self.assertEqual(report['transport_controls']['status'], 'controls_passed')
        self.assertEqual(report['middle_status'], 'no_reply')
        self.assertEqual(report['comparison_observation'], 'no_decoded_reply')
        self.assertEqual(report['state_reads'], {'planned': 3, 'attempted': 3, 'successful': 2})
        self.assertNotIn('baseline_stability', report)

    async def test_all_comparison_variants_skip_middle_after_failed_initial_control(self):
        for variant in worker.COMPARISON_VARIANTS:
            with self.subTest(variant=variant):
                self.client.send_read.reset_mock()
                self.client.send_read.side_effect = [None, response()]
                report, _ = await self.execute(variant)
                self.assertEqual(report['status'], 'inconclusive')
                self.assertEqual(report['middle_status'], 'skipped_initial_control_failed')
                self.assertEqual(report['device_reads_attempted'], 2)
                self.assertTrue(all(type(call.args[1]) is ac.GetStateCommand
                                    for call in self.client.send_read.await_args_list))

    async def test_comparison_auth_error_stops_before_final_control_without_relogin(self):
        self.client.send_read.side_effect = [response(), NewCloudError(
            'cloud_error', stage='request', cloud_error_code=3106)]
        report, _ = await self.execute('group4_compact')
        self.assertEqual(report['stop_reason'], 'authentication_or_account_limit')
        self.assertEqual(report['results'][2]['status'], 'skipped_auth_failure')
        self.assertEqual(self.client.send_read.await_count, 2)
        self.client.login.assert_awaited_once()

    async def test_group_four_rejects_another_typed_response(self):
        self.client.send_read.side_effect = [response(), response(True), response()]
        report, _ = await self.execute('group4_lua')
        self.assertEqual(report['middle_status'], 'unexpected_response')
        self.assertEqual(report['results'][1]['values'], {})
        self.assertEqual(report['results'][1]['units'], 'unverified')

    async def test_metadata_variants_report_declarations_separately_from_physical_values(self):
        for variant in ('appliance_info', 'capabilities_lua_first', 'capabilities_lua_second'):
            query = worker.COMPARISON_VARIANTS[variant]
            with self.subTest(variant=variant):
                self.client.send_read.reset_mock()
                middle = metadata_response(query, protocol_version=2)
                self.client.send_read.side_effect = [response(protocol_version=1), middle, response(protocol_version=3)]
                report, sleep = await self.execute(variant)
                commands = [call.args[1] for call in self.client.send_read.await_args_list]
                self.assertEqual([type(command) for command in commands],
                                 [ac.GetStateCommand, KnownReadCommand, ac.GetStateCommand])
                self.assertEqual(commands[1].variant, variant)
                self.assertEqual(report['state_reads'], {'planned': 2, 'attempted': 2, 'successful': 2})
                self.assertEqual(report['transport_controls']['status'], 'controls_passed')
                self.assertEqual(report['middle_status'], 'ok')
                self.assertEqual(report['results'][1]['values'], {})
                self.assertEqual([call.args[0] for call in sleep.await_args_list], [2, 2])
                self.assertEqual([row['response_metadata']['protocol_version'] for row in report['results']], [1, 2, 3])
                result = report['results'][1]
                self.assertEqual(result['payload_length'], middle.payload_length)
                self.assertNotIn('measurement_validation', result)
                self.assertNotIn('units', result)
                self.assertNotIn('PRIVATE-SERIAL', json.dumps(report))
                if query == 'appliance_info':
                    self.assertEqual(result['data_kind'], 'appliance_metadata')
                    self.assertEqual(report['comparison_observation'], 'metadata_received')
                    self.assertNotIn('response_id', result)
                    self.assertNotIn('capabilities', result)
                else:
                    self.assertEqual(result['data_kind'], 'capability_declarations')
                    self.assertEqual(report['comparison_observation'], 'capabilities_received')
                    self.assertEqual(result['response_id'], 0xB5)
                    self.assertIn(0x0216, result['capabilities']['capability_ids'])
                    self.assertEqual(result['capabilities']['raw_enums']['0x0216'], 1)

    async def test_failed_middle_cannot_inherit_a_previous_header(self):
        self.client.send_read.side_effect = [response(protocol_version=6), NewCloudError(
            'cloud_error', stage='request', cloud_error_code=3176), response(protocol_version=9)]
        report, _ = await self.execute('capabilities_lua_first')
        self.assertEqual(report['status'], 'completed')
        self.assertEqual(report['results'][0]['response_metadata']['protocol_version'], 6)
        self.assertNotIn('response_metadata', report['results'][1])
        self.assertEqual(report['results'][1]['values'], {})
        self.assertEqual(report['results'][2]['response_metadata']['protocol_version'], 9)
        self.assertEqual(report['comparison_observation'], 'no_decoded_reply')

    async def test_unexpected_and_skipped_metadata_reads_have_no_header(self):
        self.client.send_read.side_effect = [response(protocol_version=1), response(protocol_version=2), response(protocol_version=3)]
        report, _ = await self.execute('appliance_info')
        self.assertEqual(report['middle_status'], 'unexpected_response')
        self.assertNotIn('response_metadata', report['results'][1])
        self.client.send_read.side_effect = [None, response(protocol_version=4)]
        report, _ = await self.execute('capabilities_lua_second')
        self.assertNotIn('response_metadata', report['results'][0])
        self.assertEqual(report['middle_status'], 'skipped_initial_control_failed')
        self.assertNotIn('response_metadata', report['results'][1])
        self.assertEqual(report['results'][2]['response_metadata']['protocol_version'], 4)

    async def test_auth_failure_stops_remaining_queries_without_relogin(self):
        for code in (3106, 3144, 7610, 65027):
            with self.subTest(code=code):
                self.client.login.reset_mock()
                self.client.close.reset_mock()
                self.client.send_read.reset_mock()
                self.client.send_read.side_effect = [NewCloudError(
                    "cloud_error", stage="request", cloud_error_code=code)]
                report, sleep = await self.execute("baseline_long")
                self.assertEqual(report["stop_reason"], "authentication_or_account_limit")
                self.assertEqual(report["device_reads_attempted"], 1)
                self.assertEqual([r["status"] for r in report["results"]][1:],
                                 ["skipped_auth_failure", "skipped_auth_failure"])
                self.client.login.assert_awaited_once()
                self.assertEqual(self.client.send_read.await_count, 1)
                sleep.assert_not_awaited()

    async def test_failed_initial_control_skips_optional_group(self):
        self.client.send_read.side_effect = [TimeoutError("do not print"), response()]
        report, _ = await self.execute("group1")
        self.assertEqual(report["status"], "inconclusive")
        self.assertEqual(report["results"][1]["status"], "skipped_initial_control_failed")
        self.assertEqual(report["device_reads_attempted"], 2)
        self.assertTrue(all(type(call.args[1]) is ac.GetStateCommand
                            for call in self.client.send_read.await_args_list))
        self.assertNotIn("do not print", json.dumps(report))

    async def test_http_auth_or_rate_limit_stops_followup_reads(self):
        for status in (401, 403, 429):
            with self.subTest(status=status):
                self.client.send_read.reset_mock()
                self.client.send_read.side_effect = [NewCloudError(
                    "http_error", stage="request", http_status=status)]
                report, sleep = await self.execute("group1")
                self.assertEqual(report["results"][0]["http_status"], status)
                self.assertEqual(report["device_reads_attempted"], 1)
                self.assertEqual(self.client.send_read.await_count, 1)
                self.assertEqual(report["results"][1]["status"], "skipped_auth_failure")
                sleep.assert_not_awaited()

    async def test_real_report_error_pattern_retains_codes_and_no_retries(self):
        self.client.send_read.side_effect = [
            response(), NewCloudError("cloud_error", stage="request", cloud_error_code=3176),
            NewCloudError("cloud_error", stage="request", cloud_error_code=3106),
        ]
        report, _ = await self.execute("group1")
        self.assertEqual(report["status"], "inconclusive")
        self.assertEqual(report["results"][1]["cloud_error_code"], 3176)
        self.assertEqual(report["results"][2]["cloud_error_code"], 3106)
        self.assertEqual(self.client.send_read.await_count, 3)
        self.client.login.assert_awaited_once()

    async def test_missing_library_interface_fails_before_client_or_login(self):
        with patch.object(worker, "library_preflight", side_effect=worker.LibraryUnsupported):
            report, _ = await self.execute("baseline_short")
        self.factory.assert_not_called()
        self.assertEqual(report["failure"]["status"], "library_unsupported")
        self.assertEqual(report["device_reads_attempted"], 0)

    async def test_total_deadline_keeps_first_measurement_and_releases_lock(self):
        async def send(*args):
            if self.client.send_read.await_count == 1:
                return response()
            await asyncio.Event().wait()
        self.client.send_read.side_effect = send
        with patch.object(worker, "WORK_SECONDS", 0.2):
            report, _ = await self.execute("baseline_short")
        self.assertEqual(report["stop_reason"], "total_time_budget")
        self.assertEqual(report["results"][0]["status"], "ok")
        self.assertEqual(report["results"][1]["status"], "timeout")
        self.assertEqual(report["results"][2]["status"], "skipped_time_budget")
        self.assertEqual(report["device_reads_attempted"], 2)
        self.client.close.assert_awaited_once()
        descriptor = worker.acquire_lock(self.root)
        os.close(descriptor)

    async def test_cleanup_is_time_bounded_without_discarding_readings(self):
        async def close():
            await asyncio.Event().wait()
        self.client.close.side_effect = close
        with patch.object(worker, "CLEANUP_SECONDS", 0.02):
            report, _ = await self.execute("baseline_short")
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["cleanup"]["status"], "timeout")
        self.assertEqual(report["state_reads"]["successful"], 3)

    async def test_busy_lock_prevents_any_client_creation(self):
        descriptor = worker.acquire_lock(self.root)
        try:
            report, _ = await self.execute("baseline_short")
        finally:
            os.close(descriptor)
        self.factory.assert_not_called()
        self.assertEqual(report["stop_reason"], "already_running")
        self.assertEqual(report["device_reads_attempted"], 0)


class CoreWorkerCliTests(unittest.TestCase):
    def test_help_and_invalid_mode_need_no_optional_imports(self):
        path = str(TOOLS / "core-cloud-probe.py")
        help_result = subprocess.run([sys.executable, "-I", path, "--help"], capture_output=True, text=True)
        self.assertEqual(help_result.returncode, 0)
        self.assertIn("baseline_short", help_result.stdout)
        for variant in worker.COMPARISON_VARIANTS:
            self.assertIn(variant, help_result.stdout)
        bad = subprocess.run([sys.executable, "-I", path, "arbitrary_command"], capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(bad.stdout, "")
        self.assertIn("invalid choice", bad.stderr)


if __name__ == "__main__":
    unittest.main()
