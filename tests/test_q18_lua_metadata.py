"""Offline tests for the generic-model-only Lua metadata diagnostic."""
import asyncio
import json
import logging
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch

package = types.ModuleType("_mcc_lua_meta_test")
package.__path__ = [str(Path(__file__).resolve().parents[1] /
                        "custom_components" / "midea_cloud_control")]
sys.modules[package.__name__] = package

from _mcc_lua_meta_test.q18_lua_metadata import (
    ARCHIVED_REVISION, ENDPOINT, MODE, lookup_fields, read_metadata,
    summarize_metadata,
)
from _mcc_lua_meta_test.client import CloudError, MideaCloudClient


def metadata(revision=ARCHIVED_REVISION):
    return {"fileName": f"T_0000_AC_00000Q18_{revision}.lua",
            "url": "https://example.invalid/private-download?token=TEST_ONLY"}


class MetadataParsingTests(unittest.TestCase):
    def test_synthetic_model_lookup_preserves_zero(self):
        data = lookup_fields()
        self.assertEqual(len(data["applianceSn"]), 32)
        self.assertEqual(data["applianceSn"][9:17], "00000Q18")
        self.assertEqual(data["applianceSn"], "0000AC00000000Q18" + "0" * 15)
        self.assertEqual(data["modelNumber"], "0")
        self.assertEqual(data["applianceMFCode"], "0000")
        self.assertNotIn("applianceId", data)

    def test_archived_revision_is_not_hardware_evidence(self):
        result = summarize_metadata(metadata())
        self.assertEqual(result["status"], "model_metadata_returned")
        self.assertEqual(result["protocol_revision"], ARCHIVED_REVISION)
        self.assertTrue(result["same_revision_as_archive"])
        self.assertFalse(result["physical_measurements"])
        self.assertEqual(result["lookup_scope"], "generic_model_not_device_bound")

    def test_new_revision_stays_metadata_only(self):
        result = summarize_metadata(metadata("2026120101"))
        self.assertFalse(result["same_revision_as_archive"])
        self.assertFalse(result["physical_measurements"])

    def test_reject_unverified_filename(self):
        for name in ("../../T_0000_AC_00000Q18_2023072401.lua",
                     "T_0000_AC_00000Q1A_2023072401.lua",
                     "T_FFFF_AC_00000Q18_2023072401.lua",
                     "T_0000_AC_00000Q18_2026023001.lua",
                     "PRIVATE_IDENTIFIER", None, 123):
            with self.subTest(name=name):
                result = summarize_metadata({"fileName": name, "url": "https://example.invalid"})
                self.assertEqual(result["status"], "unverified_metadata")
                self.assertIsNone(result["protocol_revision"])

    def test_no_raw_metadata_or_url_leaks(self):
        result = summarize_metadata({"fileName": "PRIVATE_FILENAME",
                                     "url": "https://example.invalid/?secret=TOKEN",
                                     "serial": "PRIVATE_SERIAL",
                                     "sessionId": "PRIVATE_SESSION"})
        body = json.dumps(result)
        for secret in ("PRIVATE_FILENAME", "PRIVATE_SERIAL", "PRIVATE_SESSION",
                       "TOKEN", "example.invalid"):
            self.assertNotIn(secret, body)

    def test_empty_and_malformed_responses(self):
        self.assertEqual(summarize_metadata(None)["status"], "empty")
        for value in ([], "", 0, False, {}):
            with self.subTest(value=value):
                self.assertEqual(summarize_metadata(value)["status"], "unverified_metadata")
                self.assertIsNone(summarize_metadata(value)["protocol_revision"])


class SharedSessionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cloud = Mock()
        self.cloud._make_general_data.return_value = {"src": "1017", "sessionId": "MOCK"}
        self.cloud._api_request = AsyncMock(return_value=metadata())
        self.cloud.login = AsyncMock()
        self.client = MideaCloudClient("test@example.invalid", "test", "NetHome Plus")
        self.client._cloud = self.cloud
        self.client.connect = AsyncMock()
        self.client._send = AsyncMock()
        self.client._query_locked = AsyncMock(return_value=object())
        self.logger = logging.getLogger("midealocal.cloud")

    async def test_fixed_endpoint_no_appliance_frame_or_relogin(self):
        with patch.object(self.logger, "isEnabledFor", return_value=False):
            result = await self.client.diagnostic_read(987654321, MODE)
        self.assertEqual(result["status"], "model_metadata_returned")
        self.cloud._api_request.assert_awaited_once_with(
            endpoint=ENDPOINT, data={"src": "1017", "sessionId": "MOCK", **lookup_fields()},
            raise_for_error=True,
        )
        self.assertNotIn("987654321", repr(self.cloud._api_request.await_args))
        self.cloud.login.assert_not_awaited()
        self.client.connect.assert_not_awaited()
        self.client._send.assert_not_awaited()
        self.client._query_locked.assert_not_awaited()
        self.cloud.list_appliances.assert_not_called()

    async def test_debug_logging_prevents_request(self):
        with patch.object(self.logger, "isEnabledFor", return_value=True):
            with self.assertRaisesRegex(CloudError, "Lua metadata probe failed"):
                await self.client.diagnostic_read(1, MODE)
        self.cloud._api_request.assert_not_awaited()

    async def test_other_cloud_and_missing_session_stop(self):
        other = MideaCloudClient("test@example.invalid", "test", "Midea Air")
        other._cloud = self.cloud
        with self.assertRaisesRegex(CloudError, "requires NetHome Plus"):
            await other.diagnostic_read(1, MODE)
        self.client._cloud = None
        with self.assertRaisesRegex(CloudError, "Lua metadata probe failed"):
            await self.client.diagnostic_read(1, MODE)
        self.cloud._api_request.assert_not_awaited()

    async def test_rejection_does_not_fall_back_or_expose_error(self):
        self.cloud._api_request.side_effect = RuntimeError("PRIVATE_SESSION")
        with patch.object(self.logger, "isEnabledFor", return_value=False):
            with self.assertRaisesRegex(CloudError, "^Lua metadata probe failed$") as caught:
                await self.client.diagnostic_read(1, MODE)
        self.assertNotIn("PRIVATE_SESSION", str(caught.exception))
        self.cloud._api_request.assert_awaited_once()
        self.client.connect.assert_not_awaited()
        self.client._send.assert_not_awaited()

    async def test_metadata_and_regular_poll_share_lock(self):
        entered = asyncio.Event()
        release = asyncio.Event()
        order = []

        async def mock_metadata(**kwargs):
            order.append("meta-start")
            entered.set()
            await release.wait()
            order.append("meta-end")
            return metadata()

        async def mock_query(appliance_id):
            order.append("state")
            return object()

        self.cloud._api_request.side_effect = mock_metadata
        self.client._query_locked.side_effect = mock_query
        with patch.object(self.logger, "isEnabledFor", return_value=False):
            task = asyncio.create_task(self.client.diagnostic_read(1, MODE))
            await asyncio.wait_for(entered.wait(), 1)
            poll = asyncio.create_task(self.client.query(1))
            await asyncio.sleep(0)
            self.assertEqual(order, ["meta-start"])
            release.set()
            await asyncio.gather(task, poll)
        self.assertEqual(order, ["meta-start", "meta-end", "state"])

    async def test_malformed_general_data_stops_before_api_call(self):
        self.cloud._make_general_data.return_value = None
        with patch.object(self.logger, "isEnabledFor", return_value=False):
            with self.assertRaisesRegex(ValueError, "unsupported_cloud_client"):
                await read_metadata(self.cloud)
        self.cloud._api_request.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
