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


def diagnostic_response(variant, body=None, protocol_version=2):
    if body is None:
        if variant == 'group0_compact':
            body = bytes.fromhex('c12101400001020304000506070800090a0b0c')
        elif variant == 'group3_compact':
            body = bytes.fromhex('c12101030000000000086a')
        else:
            tag = 0x15 if variant == 'humidity_b1' else 0x09
            body = bytes([0xB1, 1, tag, 0, 0, 1, 44 if tag == 0x15 else 3, 1])
    frame = bytes([0xAA, 11 + len(body), 0xAC, 0, 0, 0, 0, 0, protocol_version, 3])
    frame += body + bytes([crc8.calculate(body)])
    frame += bytes([(-sum(frame[1:])) & 255])
    return transport._decode_response(frame, expected_variant=variant)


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

    async def execute(self, mode, **kwargs):
        with patch.object(worker.asyncio, "sleep", new_callable=AsyncMock) as sleep:
            report = await worker.run(mode, config_dir=self.root, client_factory=self.factory, **kwargs)
        self.assertEqual(self.config.read_bytes(), self.config_before)
        serialized = json.dumps(report)
        for value in ("private-account", "private-password", "987654321", "Jaśminowa"):
            self.assertNotIn(value, serialized)
        return report, sleep

    def lan_fixture(self, version=2):
        found = SimpleNamespace(version=version, safe_summary=lambda: {
            'status': 'discovered', 'lan_version': version, 'device_type': 0xAC,
            'udp_datagrams_sent': 2, 'matching_responses': 1,
            'advertised_ip_mismatch': True,
            'protocol_model_code': '00000Q1A', 'protocol_subtype': 0,
            'model_metadata_conflict': False,
            'host': 'private-host', 'token': 'private-token',
        })
        discovery = AsyncMock(return_value=found)
        lan = SimpleNamespace(authenticate=AsyncMock(), close=AsyncMock(),
                              send_read=AsyncMock(side_effect=[response(), response(), response()]))
        lan.safe_summary = lambda: {'lan_version': version,
                                   'authentication_attempts': lan.authenticate.await_count if version == 3 else 0,
                                   'read_attempts': lan.send_read.await_count,
                                   'private_field': 'private-token'}
        factory = Mock(return_value=lan)
        self.client.api_request_count = 3
        self.client.lan_credential_request_count = 0
        self.client.get_lan_credentials = AsyncMock()
        self.client.send_read.reset_mock()
        self.client.send_read.side_effect = AssertionError('No cloud AC request allowed')
        return discovery, factory, lan, found

    async def test_v2_lan_sequences_use_only_lan_ac_reads_and_never_request_credentials(self):
        for variant in set(worker.LAN_VARIANTS) - {'lan_discovery'}:
            with self.subTest(variant=variant):
                discovery, factory, lan, found = self.lan_fixture()
                query = worker.LAN_VARIANTS[variant]
                lan.send_read.side_effect = [response(), response(4 if query == 'group4' else query == 'group1'), response()]
                report, sleep = await self.execute(variant, discoverer=discovery, lan_client_factory=factory)
                self.assertEqual(report['status'], 'completed')
                self.assertEqual(report['transport'], 'lan')
                self.assertTrue(report['transport_controls']['validates_lan_reads'])
                self.assertEqual(report['device_reads_attempted'], 3)
                self.assertEqual(report['request_counts'], {
                    'cloud_api_requests': 3, 'lan_credential_api_requests': 0,
                    'udp_discovery_datagrams_sent': 2, 'udp_matching_responses': 1,
                    'cloud_ac_queries': 0, 'lan_ac_queries': 3, 'lan_authentication_attempts': 0,
                })
                discovery.assert_awaited_once_with('987654321', timeout=3)
                factory.assert_called_once_with(found, credentials=None, timeout=5)
                self.client.get_lan_credentials.assert_not_awaited()
                self.client.send_read.assert_not_awaited()
                lan.authenticate.assert_awaited_once()
                lan.close.assert_awaited_once()
                commands = [call.args[1] for call in lan.send_read.await_args_list]
                self.assertIs(type(commands[0]), ac.GetStateCommand)
                self.assertIs(type(commands[2]), ac.GetStateCommand)
                if variant == 'lan_state':
                    self.assertIs(type(commands[1]), ac.GetStateCommand)
                    self.assertEqual(report['state_reads']['successful'], 3)
                elif variant == 'lan_group1':
                    self.assertIs(type(commands[1]), ac.GetGroupDataCommand)
                    self.assertEqual(commands[1]._group, 1)
                else:
                    self.assertIs(type(commands[1]), KnownReadCommand)
                    self.assertEqual(commands[1].variant, variant[4:])
                self.assertEqual([call.args[0] for call in sleep.await_args_list], [2, 2])
                self.assertNotIn('private-host', json.dumps(report))
                self.assertNotIn('private-token', json.dumps(report))
                self.assertIs(report['lan_discovery']['advertised_ip_mismatch'], True)
        for mismatch in (True, False, 1, 'private-host', None):
            found = SimpleNamespace(safe_summary=lambda: {'advertised_ip_mismatch': mismatch})
            summary = worker.safe_discovery_summary(found)
            if type(mismatch) is bool:
                self.assertIs(summary['advertised_ip_mismatch'], mismatch)
            else:
                self.assertNotIn('advertised_ip_mismatch', summary)

    async def test_v3_uses_only_first_confirmed_credentials_once_and_keeps_them_private(self):
        discovery, factory, lan, found = self.lan_fixture(version=3)
        credential = SimpleNamespace(token=b'private-token', key=b'private-key', appliance_id='987654321')
        async def token_lookup(identifier):
            self.client.api_request_count += 1
            self.client.lan_credential_request_count += 1
            return (credential,)
        self.client.get_lan_credentials.side_effect = token_lookup
        report, _ = await self.execute('lan_state', discoverer=discovery, lan_client_factory=factory)
        factory.assert_called_once_with(found, credentials=credential, timeout=5)
        self.client.get_lan_credentials.assert_awaited_once_with('987654321')
        self.assertEqual(report['request_counts']['lan_authentication_attempts'], 1)
        self.assertEqual(report['request_counts']['cloud_api_requests'], 4)
        self.assertEqual(report['request_counts']['lan_credential_api_requests'], 1)
        self.assertNotIn('private-token', json.dumps(report))
        self.assertNotIn('private-key', json.dumps(report))

    async def test_discovery_only_keeps_cloud_controls_separate_and_has_no_lan_read_or_auth(self):
        discovery, factory, lan, _ = self.lan_fixture(version=3)
        self.client.send_read.side_effect = [response(), response()]
        report, _ = await self.execute('lan_discovery', discoverer=discovery, lan_client_factory=factory)
        self.assertEqual(report['status'], 'completed')
        self.assertEqual(report['device_reads_attempted'], 2)
        self.assertEqual(report['results'][1]['data_kind'], 'discovery')
        self.assertEqual(report['results'][1]['values'], {})
        self.assertEqual(report['transport_controls']['transport'], 'cloud_new_cbc')
        self.assertFalse(report['transport_controls']['validates_lan_reads'])
        self.assertEqual(report['request_counts']['cloud_ac_queries'], 2)
        self.assertEqual(report['request_counts']['lan_ac_queries'], 0)
        self.assertEqual(report['state_reads']['planned'], 2)
        self.assertEqual(report['lan_discovery']['protocol_model_code'], '00000Q1A')
        self.assertEqual(report['lan_discovery']['protocol_subtype'], 0)
        self.assertIs(report['lan_discovery']['model_metadata_conflict'], False)
        discovery.assert_awaited_once_with('987654321', timeout=3, listen_fixed_ports=True)
        factory.assert_not_called()
        self.client.get_lan_credentials.assert_not_awaited()
        lan.send_read.assert_not_awaited()

    def test_discovery_receive_channel_report_is_strictly_allowlisted(self):
        for source, expected in (
            ({"fixed_receive_ports_open": [7083, 15000], "matching_receive_channels": ["15000"]},
             {"fixed_receive_ports_open": [7083, 15000], "matching_receive_channels": ["15000"]}),
            ({"fixed_receive_ports_open": [7083, 9999], "matching_receive_channels": ["private-address"]}, {}),
            ({"fixed_receive_ports_open": [7083, 7083], "matching_receive_channels": ["ephemeral", "ephemeral"]}, {}),
            ({"fixed_receive_ports_open": [[7083]], "matching_receive_channels": [True]}, {}),
            ({"fixed_receive_ports_open": [], "matching_receive_channels": []},
             {"fixed_receive_ports_open": [], "matching_receive_channels": []}),
        ):
            result = {}
            worker.copy_discovery_channels(source, result)
            self.assertEqual(result, expected)

    def test_discovery_model_metadata_rechecks_types_and_conflicts(self):
        cases = [
            ('00000Q1A', 0, False, '00000Q1A', 0),
            ('00000Q1A', 65535, False, '00000Q1A', 65535),
            ('00000Q1A', True, False, '00000Q1A', None),
            ('00000Q1A', -1, False, '00000Q1A', None),
            ('00000Q1A', 65536, False, '00000Q1A', None),
            ('00000Q1A', 0, True, None, None),
            ('00000Q1A', 0, 0, None, None),
            ('00000Q1A', 0, None, None, None),
            ('00000Q1A-private-serial', 0, False, None, 0),
            ('00000Q1\n', 0, False, None, 0),
            ('00000Q1ą', 0, False, None, 0),
        ]
        for code, subtype, conflict, expected_code, expected_subtype in cases:
            with self.subTest(code=code, subtype=subtype, conflict=conflict):
                found = SimpleNamespace(safe_summary=lambda: {
                    'protocol_model_code': code, 'protocol_subtype': subtype,
                    'model_metadata_conflict': conflict, 'serial': 'private-serial',
                    'mac': 'private-mac', 'token': 'private-token',
                })
                result = worker.safe_discovery_summary(found)
                self.assertEqual(result['protocol_model_code'], expected_code)
                self.assertEqual(result['protocol_subtype'], expected_subtype)
                for private in ('private-serial', 'private-mac', 'private-token'):
                    self.assertNotIn(private, json.dumps(result))

    def test_discovery_transport_metadata_is_allowlisted(self):
        for relation in ("all_zero", "derived_little", "derived_big", "derived_both",
                         "different", "mixed_observations", "private-raw-id", None):
            found = SimpleNamespace(safe_summary=lambda: {
                "v3_trailer_relation": relation, "transport_metadata_conflict": False,
                "udp_discovery_version": 3, "appliance_protocol_code": 8,
                "raw_trailer": "private-raw-id",
            })
            result = worker.safe_discovery_summary(found)
            self.assertEqual(result.get("v3_trailer_relation"),
                             None if relation == "private-raw-id" else relation)
            self.assertEqual(result["udp_discovery_version"], 3)
            self.assertEqual(result["appliance_protocol_code"], 8)
            self.assertNotIn("private-raw-id", json.dumps(result))
        for conflict, version, code in ((True, 3, 8), (False, True, 256),
                                        (None, 4, 8), (0, 3, 8)):
            found = SimpleNamespace(safe_summary=lambda: {
                "transport_metadata_conflict": conflict,
                "udp_discovery_version": version, "appliance_protocol_code": code,
            })
            result = worker.safe_discovery_summary(found)
            self.assertNotIn("udp_discovery_version", result)
            self.assertNotIn("appliance_protocol_code", result)

    def test_advertised_module_metadata_is_revalidated_before_report(self):
        for transport, connection, label, server, maximum, active, valid in (
            (False, False, "210001012312", False, 4, 0, True),
            (False, False, "secret-string", 1, 3, 4, False),
            (True, True, "210001012312", True, 4, 1, False),
            (None, None, "210001012312", True, 4, 1, False),
            (False, False, "000000000000", None, True, False, False),
        ):
            found = SimpleNamespace(safe_summary=lambda: {
                "transport_metadata_conflict": transport,
                "connection_metadata_conflict": connection,
                "advertised_protocol_version": label,
                "advertised_server_connected": server,
                "advertised_max_tcp_count": maximum,
                "advertised_current_tcp_count": active,
            })
            result = worker.safe_discovery_summary(found)
            if valid:
                self.assertEqual(result["advertised_protocol_version"], label)
                self.assertIs(result["advertised_server_connected"], server)
                self.assertEqual(result["advertised_max_tcp_count"], maximum)
                self.assertEqual(result["advertised_current_tcp_count"], active)
            else:
                for key in ("advertised_protocol_version", "advertised_server_connected",
                            "advertised_max_tcp_count", "advertised_current_tcp_count"):
                    self.assertNotIn(key, result)

    async def test_discovery_failure_stops_without_queries_or_claiming_unsupported(self):
        discovery, factory, lan, _ = self.lan_fixture()
        error = worker.LanSetupFailed('discovery_timeout', 'discovery')
        error.details['udp_datagrams_sent'] = 2
        error.details['private_field'] = 'private-token'
        discovery.side_effect = error
        report, _ = await self.execute('lan_group1', discoverer=discovery, lan_client_factory=factory)
        self.assertEqual(report['failure']['status'], 'discovery_timeout')
        self.assertEqual(report['device_reads_attempted'], 0)
        self.assertEqual(report['request_counts']['udp_discovery_datagrams_sent'], 2)
        self.assertNotIn('unsupported', json.dumps(report))
        self.assertNotIn('private-token', json.dumps(report))
        factory.assert_not_called()
        lan.send_read.assert_not_awaited()
        self.client.send_read.assert_not_awaited()
        self.client.get_lan_credentials.assert_not_awaited()

    async def test_discovery_only_negative_result_keeps_its_final_cloud_control(self):
        discovery, factory, lan, _ = self.lan_fixture()
        self.client.send_read.side_effect = [response(), response()]
        error = worker.LanSetupFailed('discovery_timeout', 'discovery')
        error.details['udp_datagrams_sent'] = 2
        error.details['fixed_receive_ports_open'] = [7083, 15000]
        error.details['matching_receive_channels'] = []
        discovery.side_effect = error
        report, _ = await self.execute('lan_discovery', discoverer=discovery, lan_client_factory=factory)
        self.assertEqual(report['middle_status'], 'discovery_timeout')
        self.assertEqual(report['results'][1]['fixed_receive_ports_open'], [7083, 15000])
        self.assertEqual(report['results'][1]['matching_receive_channels'], [])
        self.assertEqual(report['comparison_observation'], 'no_decoded_reply')
        self.assertEqual(report['transport_controls']['status'], 'controls_passed')
        self.assertFalse(report['transport_controls']['validates_lan_reads'])
        self.assertEqual(report['results'][2]['status'], 'ok')
        self.assertEqual(self.client.send_read.await_count, 2)
        self.assertEqual(report['device_reads_attempted'], 2)
        self.assertEqual(report['request_counts']['lan_ac_queries'], 0)
        self.assertNotIn('unsupported', json.dumps(report))
        factory.assert_not_called()
        self.client.get_lan_credentials.assert_not_awaited()
        lan.send_read.assert_not_awaited()

    async def test_missing_credentials_and_auth_failure_stop_without_fallback_or_ac_queries(self):
        for missing in (True, False):
            with self.subTest(missing=missing):
                discovery, factory, lan, _ = self.lan_fixture(version=3)
                self.client.get_lan_credentials.return_value = () if missing else (object(),)
                if not missing:
                    lan.authenticate.side_effect = worker.LanSetupFailed('lan_authentication_failed', 'authentication')
                report, _ = await self.execute('lan_state', discoverer=discovery, lan_client_factory=factory)
                expected = 'missing_lan_credentials' if missing else 'lan_authentication_failed'
                self.assertEqual(report['failure']['status'], expected)
                self.assertEqual(report['device_reads_attempted'], 0)
                self.client.get_lan_credentials.assert_awaited_once()
                self.client.send_read.assert_not_awaited()
                lan.send_read.assert_not_awaited()
                if missing:
                    factory.assert_not_called()
                else:
                    lan.authenticate.assert_awaited_once()
                    lan.close.assert_awaited_once()

    async def test_lan_auth_failure_during_middle_read_stops_final_read(self):
        discovery, factory, lan, _ = self.lan_fixture(version=3)
        self.client.get_lan_credentials.return_value = (object(),)
        lan.send_read.side_effect = [response(), worker.LanSetupFailed('lan_authentication_failed', 'authentication')]
        report, _ = await self.execute('lan_group1', discoverer=discovery, lan_client_factory=factory)
        self.assertEqual(report['middle_status'], 'lan_authentication_failed')
        self.assertEqual(report['results'][2]['status'], 'skipped_auth_failure')
        self.assertEqual(lan.send_read.await_count, 2)
        self.assertNotIn('response_metadata', report['results'][1])

    async def test_v3_timeout_does_not_count_unsent_final_control_as_an_ac_query(self):
        discovery, factory, lan, _ = self.lan_fixture(version=3)
        self.client.get_lan_credentials.return_value = (object(),)
        transmitted = 0

        async def send_read(identifier, command):
            nonlocal transmitted
            if transmitted == 0:
                transmitted += 1
                return response()
            if transmitted == 1:
                transmitted += 1
                raise worker.LanSetupFailed('no_reply', 'request')
            raise worker.LanSetupFailed('lan_authentication_failed', 'authentication')

        lan.send_read.side_effect = send_read
        lan.safe_summary = lambda: {
            'lan_version': 3, 'authentication_attempts': lan.authenticate.await_count,
            'read_attempts': transmitted,
        }
        report, _ = await self.execute('lan_group1', discoverer=discovery, lan_client_factory=factory)
        self.assertEqual(report['middle_status'], 'no_reply')
        self.assertEqual(report['results'][2]['status'], 'lan_authentication_failed')
        self.assertFalse(report['results'][2]['attempted'])
        self.assertEqual(report['state_reads'], {'planned': 2, 'attempted': 1, 'successful': 1})
        self.assertEqual(report['device_reads_attempted'], 2)
        self.assertEqual(report['request_counts']['lan_ac_queries'], 2)
        self.assertEqual(report['transport_controls']['status'], 'inconclusive')
        self.assertFalse(report['transport_controls']['validates_lan_reads'])
        lan.authenticate.assert_awaited_once()
        self.client.get_lan_credentials.assert_awaited_once()
        self.client.send_read.assert_not_awaited()

    async def test_both_clients_share_one_cleanup_budget(self):
        discovery, factory, lan, _ = self.lan_fixture()
        async def blocked_close():
            await asyncio.Event().wait()
        lan.close.side_effect = blocked_close
        self.client.close.side_effect = blocked_close
        with patch.object(worker, 'CLEANUP_SECONDS', 0.02):
            report, _ = await self.execute('lan_state', discoverer=discovery, lan_client_factory=factory)
        self.assertEqual(report['status'], 'completed')
        self.assertEqual(report['cleanup']['status'], 'timeout')
        self.client.close.assert_awaited_once()
        lan.close.assert_awaited_once()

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
        for variant in ('state_lua', 'group1_compact', 'group4_lua', 'group4_compact',
                        'state_uart', 'group1_homekit', 'group4_uart', 'group4_iobroker',
                        'group4_nodered'):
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
                count = 3 if query == 'state' else 2
                self.assertEqual(report['state_reads'], {'planned': count, 'attempted': count, 'successful': count})
                self.assertEqual(report['transport_controls']['status'], 'controls_passed')
                self.assertEqual(report['middle_status'], 'ok')
                self.assertEqual(report['comparison_observation'], 'decoded')
                self.assertNotIn('baseline_stability', report)
                self.assertEqual([call.args[0] for call in sleep.await_args_list], [2, 2])

    async def test_relay_variants_use_only_one_differential_middle_read(self):
        for variant, group in (("state_full_relay", False), ("group1_full_relay", True),
                               ("state_wait_relay", False), ("group1_wait_relay", True)):
            with self.subTest(variant=variant):
                self.client.send_read.reset_mock()
                self.client.send_read.side_effect = [response(), response(group), response()]
                report, _ = await self.execute(variant)
                commands = [call.args[1] for call in self.client.send_read.await_args_list]
                self.assertEqual([type(command) for command in commands],
                                 [ac.GetStateCommand, transport.RelayReadCommand, ac.GetStateCommand])
                self.assertEqual(commands[1].variant, variant)
                self.assertEqual(report["middle_status"], "ok")
                self.assertEqual(report["requested_sequence"], ["state_before", variant, "state_after"])

    async def test_group_four_reports_only_raw_selected_values_without_physical_units(self):
        for variant in ('group4_lua', 'group4_compact', 'group4_uart',
                        'group4_iobroker', 'group4_nodered'):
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

    async def test_new_diagnostic_variants_have_exact_middle_and_unverified_values(self):
        for variant in ('group0_compact', 'group3_compact', 'humidity_b1', 'louver_vertical_b1'):
            with self.subTest(variant=variant):
                self.client.send_read.reset_mock()
                middle = diagnostic_response(variant)
                self.client.send_read.side_effect = [response(), middle, response()]
                report, sleep = await self.execute(variant)
                commands = [call.args[1] for call in self.client.send_read.await_args_list]
                self.assertEqual([type(command) for command in commands],
                                 [ac.GetStateCommand, KnownReadCommand, ac.GetStateCommand])
                self.assertEqual(commands[1].variant, variant)
                self.assertEqual(report['requested_sequence'], ['state_before', variant, 'state_after'])
                self.assertEqual(report['state_reads'], {'planned': 2, 'attempted': 2, 'successful': 2})
                self.assertEqual(report['transport_controls']['status'], 'controls_passed')
                self.assertEqual(report['device_reads_attempted'], 3)
                self.assertEqual(report['middle_status'], 'ok')
                self.assertEqual(report['comparison_observation'], 'received')
                result = report['results'][1]
                self.assertTrue(result['values'])
                self.assertEqual(result['measurement_validation'], 'not_performed')
                self.assertIs(result['units_verified'], False)
                self.assertEqual(result['payload_length'], len(middle.payload))
                self.assertEqual(result['response_metadata']['protocol_version'], 2)
                if variant == 'group0_compact':
                    self.assertIs(result['counter_semantics_verified'], False)
                    self.assertNotIn('compressor', json.dumps(result))
                    self.assertEqual(result['values']['total_operating_days_raw'], 5)
                elif variant == 'group3_compact':
                    self.assertEqual(result['values'], {
                        'outdoor_fan_speed_raw': 106, 'outdoor_fan_speed_source_rpm': 848})
                    self.assertEqual(result['rpm_interpretation'], 'source_derived_unverified_actual_vs_target')
                elif variant == 'humidity_b1':
                    self.assertEqual(result['values'], {'indoor_humidity_percent': 44})
                else:
                    self.assertEqual(result['values'], {'louver_vertical_raw': 3})
                    self.assertNotIn('degrees', json.dumps(result))
                self.assertEqual([call.args[0] for call in sleep.await_args_list], [2, 2])

    async def test_b1_missing_invalid_and_device_status_keep_reply_evidence_without_ok(self):
        cases = [
            ('b10001', 'no_decoded_values', 'missing', {}),
            ('b1011500000001', 'no_decoded_values', 'missing', {}),
            ('b101150000010001', 'no_decoded_values', 'missing', {}),
            ('b10115000001ff01', 'no_decoded_values', 'missing', {}),
            ('b1011500100001', 'device_status', 'device_status', {}),
            ('b101150000016501', 'invalid_value', 'invalid_value', {'indoor_humidity_raw': 101}),
        ]
        for body, status, observation, values in cases:
            with self.subTest(body=body):
                self.client.send_read.reset_mock()
                self.client.send_read.side_effect = [response(), diagnostic_response('humidity_b1', bytes.fromhex(body)), response()]
                report, _ = await self.execute('humidity_b1')
                self.assertEqual(report['status'], 'completed')
                self.assertEqual(report['middle_status'], status)
                self.assertEqual(report['comparison_observation'], observation)
                self.assertEqual(report['results'][1]['values'], values)
                self.assertNotIn('indoor_humidity_percent', report['results'][1]['values'])
                self.assertEqual(report['results'][1]['response_metadata']['protocol_version'], 2)
                self.assertEqual(self.client.send_read.await_count, 3)
                if status == 'device_status':
                    self.assertEqual(report['results'][1]['device_status_code'], 0x10)

    async def test_diagnostic_reader_rejects_another_typed_variant_and_stops_on_auth_failure(self):
        self.client.send_read.side_effect = [response(), diagnostic_response('group3_compact'), response()]
        report, _ = await self.execute('humidity_b1')
        self.assertEqual(report['middle_status'], 'unexpected_response')
        self.assertEqual(report['results'][1]['values'], {})
        self.assertNotIn('response_metadata', report['results'][1])
        self.client.send_read.reset_mock()
        self.client.login.reset_mock()
        self.client.send_read.side_effect = [response(), NewCloudError(
            'cloud_error', stage='request', cloud_error_code=3106)]
        report, _ = await self.execute('humidity_b1')
        self.assertEqual(report['stop_reason'], 'authentication_or_account_limit')
        self.assertEqual(report['results'][2]['status'], 'skipped_auth_failure')
        self.assertEqual(self.client.send_read.await_count, 2)
        self.client.login.assert_awaited_once()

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
        for variant in set(worker.COMPARISON_VARIANTS) - set(worker.LAN_VARIANTS):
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
        for variant in ('appliance_info', 'capabilities_lua_first', 'capabilities_lua_second',
                        'capabilities_nodered'):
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
