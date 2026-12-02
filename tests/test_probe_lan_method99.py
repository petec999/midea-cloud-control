"""Offline tests for the owner-local method 99 probe."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import sys
TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
spec = importlib.util.spec_from_file_location("probe_method99", TOOLS / "probe-lan-method99.py")
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class DefaultSourceTests(unittest.TestCase):
    def test_literal_only_and_pinned_blob(self):
        raw = ('DEFAULT_KEYS = {99: {"token": "' + 'aa' * 64
               + '", "key": "' + 'bb' * 32 + '"}}\n'
               + 'raise RuntimeError("never execute")\n').encode()
        digest = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "source.py"
            path.write_bytes(raw)
            self.assertEqual(probe.default_pair(path, digest), (b"\xaa" * 64, b"\xbb" * 32))
            with self.assertRaises(ValueError):
                probe.default_pair(path)
            path.write_bytes(raw + b"# changed")
            with self.assertRaises(ValueError):
                probe.default_pair(path, digest)


class ProbeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.device = SimpleNamespace(
            version=3, protocol_model_code="00000Q18", protocol_subtype=0,
            model_metadata_conflict=False,
            safe_summary=lambda: {"lan_version": 3},
        )
        self.discovery = AsyncMock(return_value=self.device)
        self.client = SimpleNamespace(
            authenticate=AsyncMock(), close=AsyncMock(),
            safe_summary=lambda: {"authentication_attempts": 1, "read_attempts": 0},
        )
        self.created = []

    def make_client(self, device, credentials, timeout):
        self.created.append((device, credentials, timeout))
        return self.client

    async def trial(self):
        with patch.object(probe, "selected_id", return_value="123"):
            return await probe.run("/unused", "/unused", discovery=self.discovery,
                                   client_factory=self.make_client,
                                   pair_loader=lambda _: (bytes(64), bytes(32)))

    async def test_rejection_stops_before_read(self):
        self.client.authenticate.side_effect = probe.LanReadError(
            "lan_authentication_failed", stage="authentication")
        with patch.object(probe.helpers, "read_once", new=AsyncMock()) as reader:
            report = await self.trial()
            reader.assert_not_awaited()
        self.assertEqual(report["authorization"], "lan_authentication_failed")
        self.assertEqual(report["authentication_attempts"], 1)
        self.assertEqual(report["group1"]["status"], "not_run")
        self.client.authenticate.assert_awaited_once()
        self.client.close.assert_awaited_once()
        self.assertEqual(len(self.created), 1)
        self.assertEqual(self.created[0][1].appliance_id, "123")
        self.assertEqual(report["cloud_requests"], 0)

    async def test_wrong_device_not_authenticated(self):
        self.device.protocol_subtype = 8
        report = await self.trial()
        self.assertEqual(report["status"], "unexpected_device_metadata")
        self.assertEqual(self.created, [])
        self.client.authenticate.assert_not_awaited()

    async def test_success_uses_only_three_reads(self):
        with patch.object(probe.helpers, "read_once", new=AsyncMock(
                side_effect=[{"status": "ok"}, {"status": "ok"}, {"status": "ok"}])) as reader:
            with patch.object(probe.asyncio, "sleep", new=AsyncMock()):
                report = await self.trial()
        self.assertEqual(report["authorization"], "ok")
        self.assertEqual(report["status"], "authenticated_read_trial_completed")
        self.assertEqual([call.args[-1] for call in reader.await_args_list],
                         ["state_before", "group1", "state_after"])
        self.client.authenticate.assert_awaited_once()
        self.client.close.assert_awaited_once()
        self.assertEqual(report["device_writes"], 0)
