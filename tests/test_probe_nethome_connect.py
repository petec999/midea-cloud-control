"""Offline tests for the pinned, owner-scoped NetHome Connect probe."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
spec = importlib.util.spec_from_file_location("probe_nethome_connect", TOOLS / "probe-nethome-connect.py")
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class GuardTests(unittest.IsolatedAsyncioTestCase):
    async def test_exact_sequence_and_region(self):
        guard = probe.RequestGuard()
        for host, path in zip(("mapp.appsmb.com", "mapp.appsmb.com",
                               "mapp-eu.appsmb.com"), probe.PATHS):
            await guard.check(httpx.Request("POST", "https://" + host + path))
        self.assertEqual(guard.attempted, 3)
        with self.assertRaises(ValueError):
            await guard.check(httpx.Request("POST", "https://mapp.appsmb.com" + probe.PATHS[2]))

    async def test_invalid_requests_stopped(self):
        for method, url in (
            ("GET", "https://mapp.appsmb.com" + probe.PATHS[0]),
            ("POST", "http://mapp.appsmb.com" + probe.PATHS[0]),
            ("POST", "https://other.invalid" + probe.PATHS[0]),
            ("POST", "https://mapp-eu.appsmb.com" + probe.PATHS[0]),
            ("POST", "https://mapp.appsmb.com" + probe.PATHS[2]),
            ("POST", "https://mapp.appsmb.com" + probe.PATHS[0] + "?unexpected=1"),
            ("POST", "https://mapp.appsmb.com:8443" + probe.PATHS[0]),
        ):
            guard = probe.RequestGuard()
            with self.assertRaises(ValueError):
                await guard.check(httpx.Request(method, url))
            self.assertEqual(guard.attempted, 0)


class PinTests(unittest.TestCase):
    def test_exact_git_blob(self):
        raw = b"VALUE = 7\n"
        digest = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "source.py"
            path.write_bytes(raw)
            self.assertEqual(probe.load_pinned_client(path, digest).VALUE, 7)
            with self.assertRaises(ValueError):
                probe.load_pinned_client(path)
            path.write_bytes(raw + b"# changed")
            with self.assertRaises(ValueError):
                probe.load_pinned_client(path, digest)


class ProbeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.creds = SimpleNamespace(account="test@example.invalid", password="synthetic-only",
                                     appliance_id="123")
        self.device = SimpleNamespace(
            version=3, protocol_model_code="00000Q18", protocol_subtype=0,
            model_metadata_conflict=False, _appliance_id="123",
            safe_summary=lambda: {"lan_version": 3},
        )
        self.account = SimpleNamespace(
            check_login=AsyncMock(), get_token=AsyncMock(return_value=("aa" * 64, "bb" * 32)),
        )
        self.upstream = SimpleNamespace(NetHomeAccountClient=lambda http: self.account)
        self.client = SimpleNamespace(
            authenticate=AsyncMock(), close=AsyncMock(),
            safe_summary=lambda: {"authentication_attempts": 1, "read_attempts": 0},
        )
        self.discover = AsyncMock(return_value=self.device)
        self.lan = []
        self.network = []

    def make_lan(self, device, pair, timeout):
        self.lan.append(pair.appliance_id)
        return self.client

    def unexpected_http(self, request):
        self.network.append(request.url.path)
        raise AssertionError("unexpected network in synthetic test")

    async def trial(self):
        with patch.object(probe.helpers, "load_ha_credentials", return_value=self.creds):
            return await probe.run("/unused", "/unused", discover=self.discover,
                                   upstream_loader=lambda _: self.upstream,
                                   lan_factory=self.make_lan,
                                   http_transport=httpx.MockTransport(self.unexpected_http))

    async def test_9999_stops_before_lan(self):
        error = RuntimeError("private message")
        error.code = 9999
        self.account.get_token.side_effect = error
        report = await self.trial()
        self.assertEqual(report["login"], "ok")
        self.assertEqual(report["token_status"], "failed")
        self.assertEqual(report["failure"]["cloud_error_code"], 9999)
        self.assertEqual(report["authorization"], "not_run")
        self.assertEqual(self.lan, [])
        self.account.get_token.assert_awaited_once_with(probe._lan_udpid("123", "big"))
        self.assertNotIn("private message", json.dumps(report))
        self.assertNotIn("synthetic-only", json.dumps(report))

    async def test_nonmatching_discovery_stops_before_cloud(self):
        self.device._appliance_id = "124"
        report = await self.trial()
        self.assertEqual(report["status"], "unexpected_device_metadata")
        self.account.check_login.assert_not_awaited()
        self.assertEqual(self.lan, [])

    async def test_rejected_handshake_stops_before_read(self):
        self.client.authenticate.side_effect = probe.LanReadError(
            "lan_authentication_failed", stage="authentication")
        with patch.object(probe.helpers, "read_once", new=AsyncMock()) as reader:
            report = await self.trial()
            reader.assert_not_awaited()
        self.assertEqual(report["token_status"], "ok")
        self.assertEqual(report["authorization"], "lan_authentication_failed")
        self.client.authenticate.assert_awaited_once()
        self.client.close.assert_awaited_once()

    async def test_success_only_three_reads(self):
        with patch.object(probe.helpers, "read_once", new=AsyncMock(
                side_effect=[{"status": "ok"}, {"status": "ok"}, {"status": "ok"}])) as reader:
            with patch.object(probe.asyncio, "sleep", new=AsyncMock()):
                report = await self.trial()
        self.assertEqual(report["authorization"], "ok")
        self.assertEqual(report["status"], "authenticated_read_trial_completed")
        self.assertEqual([call.args[-1] for call in reader.await_args_list],
                         ["state_before", "group1", "state_after"])
        self.assertEqual(self.lan, ["123"])
        self.client.authenticate.assert_awaited_once()
        self.client.close.assert_awaited_once()
        self.assertEqual(report["device_writes"], 0)
        self.assertEqual(self.network, [])

    async def test_failed_control_stops_before_group(self):
        with patch.object(probe.helpers, "read_once", new=AsyncMock(return_value={"status": "no_reply"})) as reader:
            with patch.object(probe.asyncio, "sleep", new=AsyncMock()):
                report = await self.trial()
        self.assertEqual(report["status"], "authenticated_control_failed")
        self.assertEqual(report["group1"]["status"], "not_run")
        reader.assert_awaited_once()
        self.client.close.assert_awaited_once()
