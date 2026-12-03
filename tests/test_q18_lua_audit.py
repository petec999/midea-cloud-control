"""Static Lua audit tests; no account, appliance, or live cloud request."""
import hashlib
import importlib.util
import ipaddress
import json
import logging
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, Mock, MagicMock, patch

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

package = types.ModuleType("_mcc_lua_audit_test")
package.__path__ = [str(Path(__file__).resolve().parents[1] /
                        "custom_components" / "midea_cloud_control")]
sys.modules[package.__name__] = package

from _mcc_lua_audit_test import q18_lua_audit as audit
from _mcc_lua_audit_test.client import MideaCloudClient, CloudError

SAMPLE = """
local function binToModel(binData)
    keyP["real_time_power"] = messageBytes[16]
end
function dataToJson(jsonCmd) return "" end
function jsonToData(jsonCmd)
    -- queryType == "group_data_one"
    --[=[ bodyBytes[0] = 0x41; compressor_frequency ]=]
    local text = 'queryType == "group_data_seven"'
    if queryType == "group_data_four" then
        bodyBytes[0] = 0x41
        bodyBytes[1] = 0x21
        bodyBytes[2] = 0x01
        bodyBytes[3] = 0x44
    elseif queryType == "group_data_five" then
        bodyBytes[0] = 65
        bodyBytes[1] = 33
        bodyBytes[2] = 1
        bodyBytes[3] = 69
    else
        bodyBytes[0] = 0xB1
    end
end
"""


def encrypt_fixture(source):
    key = str(audit.SUPPORTED_CLOUDS["NetHome Plus"]["app_key"])
    d = hashlib.sha256(key.encode("ascii")).hexdigest()
    cipher = AES.new(d[:16].encode("ascii"), AES.MODE_CBC, iv=d[16:32].encode("ascii"))
    return cipher.encrypt(pad(source.encode(), 16)).hex().encode()


class StaticTests(unittest.TestCase):
    def test_literal_groups_and_comments(self):
        r = audit.inspect_source(SAMPLE)
        self.assertTrue(r["recognized_legacy_structure"])
        self.assertEqual(r["named_query_count"], 2)
        self.assertEqual(r["literal_c1_groups"], [4, 5])
        self.assertEqual(r["additional_literal_c1_groups"], [])
        self.assertEqual(r["engineering_key_candidates"], ["real_time_power"])
        self.assertFalse(r["physical_measurements"])
        self.assertFalse(r["model_binding_verified"])

    def test_new_literal_group_is_candidate_only(self):
        changed = SAMPLE.replace('group_data_four', 'group_data_one').replace('0x44', '0x41')
        r = audit.inspect_source(changed)
        self.assertEqual(r["additional_literal_c1_groups"], [1])
        self.assertFalse(r["physical_measurements"])

    def test_malformed_lua_and_cbc_rejected(self):
        for src in ("--[=[broken", "local x = 'broken"):
            with self.assertRaises(ValueError):
                audit.inspect_source(src)
        for raw in (b"", b"xyz", b"0", b"0" * (audit.MAX_CIPHERTEXT + 1)):
            with self.assertRaises(ValueError):
                audit.decode_definition(raw)

    def test_cbc_fixture_roundtrip(self):
        self.assertEqual(audit.decode_definition(encrypt_fixture(SAMPLE)), SAMPLE)

    def test_vendor_https_url(self):
        self.assertIsNotNone(audit.vendor_url("https://cdn.smartmidea.net/file.lua?sig=test"))
        for url in (
            "http://cdn.smartmidea.net/file.lua",
            "https://cdn.smartmidea.net.evil.example/file.lua",
            "https://user@cdn.smartmidea.net/file.lua",
            "https://cdn.smartmidea.net:444/file.lua",
            "https://127.0.0.1/file.lua",
            "https://[::1]/file.lua",
            "https://cdn.smartmidea.net/file.lua#fragment",
            "https://cdn.smartmidea.net\\\\@evil.example/file.lua",
            "https://cdn.smartmidea.net/ a.lua",
            "https://cdn.smartmidea.net/",
        ):
            with self.subTest(url=url):
                self.assertIsNone(audit.vendor_url(url))

    def test_reference_shapes_separate_rejection_from_domain(self):
        cases = [
            ("http://cdn.smartmidea.net/file.lua", "smartmidea.net", "non_https"),
            ("https://midea-lua.s3.amazonaws.com/file.lua?sig=PRIVATE_TEST", "aws", "host_not_allowlisted"),
            ("https://cdn.smartmidea.net:444/file.lua", "smartmidea.net", "unexpected_port"),
            ("https://cdn.smartmidea.net/", "smartmidea.net", "missing_file_path"),
            ("https://cdn.smartmidea.net/file.lua", "smartmidea.net", None),
            ("https://127.0.0.1/file.lua", "ip_literal", "host_not_allowlisted"),
            ("https://cdn.smartmidea.net.bad.example/file.lua", "other_dns", "host_not_allowlisted"),
            ("https://user:PRIVATE_TEST@cdn.smartmidea.net/file.lua", "smartmidea.net", "userinfo_not_allowed"),
        ]
        for url, family, reason in cases:
            with self.subTest(family=family, reason=reason):
                result = audit.reference_shape({"url": url, "fileName": "PRIVATE_TEST.lua"})
                self.assertEqual(result["host_family"], family)
                self.assertEqual(result["url_rejection"], reason)
                self.assertNotIn("PRIVATE_TEST", json.dumps(result))
                self.assertNotIn("https://", json.dumps(result))
                self.assertNotIn("/file.lua", json.dumps(result))

    def test_filename_shapes_and_privacy(self):
        for name, shape in ((None, "missing"), (12, "nonstring"), ("", "empty"),
                            ("T_0000_AC_00000Q18_2023072401.lua", "q18_named_revision"),
                            ("00000Q18-other", "q18_other_format"), ("PRIVATE.lua", "other_lua_name"),
                            ("PRIVATE", "other_format")):
            r = audit.reference_shape({"fileName": name})
            self.assertEqual(r["filename_shape"], shape)
            self.assertNotIn("PRIVATE", json.dumps(r))

    def test_public_brand_hint_does_not_authorize_aws(self):
        url = "https://midea-lua.s3.amazonaws.com/file.lua"
        r = audit.reference_shape({"url": url})
        # The strict hint may withhold hosts with numeric labels such as s3.
        self.assertEqual(r["host_family"], "aws")
        self.assertIsNone(audit.vendor_url(url))
        r = audit.reference_shape({"url": "https://midea-files.amazonaws.com/file.lua"})
        self.assertEqual(r.get("vendor_branded_host_hint"), "midea-files.amazonaws.com")
        self.assertEqual(r["url_rejection"], "host_not_allowlisted")

    def test_legacy_fixture_roundtrip(self):
        key = str(audit.SUPPORTED_CLOUDS["NetHome Plus"]["app_key"])
        digest = hashlib.md5(key.encode("ascii"), usedforsecurity=False).hexdigest()
        cipher = AES.new(digest[:16].encode("ascii"), AES.MODE_ECB)
        raw = cipher.encrypt(pad(SAMPLE.encode(), 16)).hex().encode()
        self.assertEqual(audit.decode_definition(raw, legacy=True), SAMPLE)

    @unittest.skipUnless(os.environ.get("Q18_PUBLIC_ARCHIVE"), "public fixture not supplied")
    def test_actual_public_archive(self):
        path = Path(os.environ["Q18_PUBLIC_ARCHIVE"])
        raw = path.read_bytes()
        self.assertIn(audit.blob_id(raw), audit.ARCHIVE_BLOBS)
        r = audit.inspect_source(raw.decode("utf-8"))
        self.assertTrue(r["matches_public_archive_blob"])
        self.assertTrue(r["recognized_legacy_structure"])
        self.assertEqual(r["literal_c1_groups"], [4, 5])
        self.assertEqual(r["additional_literal_c1_groups"], [])
        self.assertIn("real_time_power", r["engineering_key_candidates"])
        self.assertNotIn("compressor_frequency", r["engineering_key_candidates"])
        print("PUBLIC_Q18_ARCHIVE_AUDIT", json.dumps(r, sort_keys=True))


class AsyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cloud = Mock()
        self.cloud._make_general_data.return_value = {"src": "1017", "sessionId": "PRIVATE_TEST"}
        self.cloud._api_request = AsyncMock(return_value={
            "url": "https://cdn.smartmidea.net/file.lua?signature=PRIVATE_TEST",
            "fileName": "unknown.lua",
        })
        self.cloud.login = AsyncMock()

    async def test_source_audit_uses_single_metadata_read_and_anonymous_fetch(self):
        with patch.object(audit, "download_definition", new=AsyncMock(return_value=encrypt_fixture(SAMPLE))) as fetch:
            result = await audit.audit_definition(self.cloud)
        self.cloud._api_request.assert_awaited_once()
        fetch.assert_awaited_once()
        self.cloud.login.assert_not_awaited()
        self.assertEqual(result["status"], "static_source_audited")
        self.assertEqual(result["literal_c1_groups"], [4, 5])
        self.assertFalse(result["filename_mentions_q18"])
        self.assertNotIn("PRIVATE_TEST", json.dumps(result))
        self.assertNotIn("https://", json.dumps(result))

    async def test_unverified_host_does_not_download(self):
        self.cloud._api_request.return_value = {
            "url": "https://127.0.0.1/secret", "fileName": "unknown.lua"}
        with patch.object(audit, "download_definition", new=AsyncMock()) as fetch:
            r = await audit.audit_definition(self.cloud)
        self.assertEqual(r["status"], "download_host_or_url_not_verified")
        fetch.assert_not_awaited()

    async def test_blocked_cbc_uses_one_legacy_lookup_with_zero_subtype(self):
        self.cloud._api_request.side_effect = [
            {"url": "http://cdn.smartmidea.net/cbc.lua", "fileName": None},
            {"url": "https://cdn.smartmidea.net/legacy.lua", "fileName": "T_0000_AC_00000Q18_2023072401.lua"},
        ]
        key = str(audit.SUPPORTED_CLOUDS["NetHome Plus"]["app_key"])
        digest = hashlib.md5(key.encode("ascii"), usedforsecurity=False).hexdigest()
        cipher = AES.new(digest[:16].encode("ascii"), AES.MODE_ECB)
        raw = cipher.encrypt(pad(SAMPLE.encode(), 16)).hex().encode()
        with patch.object(audit, "download_definition", new=AsyncMock(return_value=raw)) as fetch:
            r = await audit.audit_definition(self.cloud)
        self.assertEqual(r["status"], "static_source_audited")
        self.assertEqual(r["endpoint"], "legacy")
        self.assertEqual(r["attempts"][0]["url_rejection"], "non_https")
        self.assertEqual(r["literal_c1_groups"], [4, 5])
        self.assertEqual([x.kwargs["endpoint"] for x in self.cloud._api_request.await_args_list],
                         [audit.ENDPOINT, audit.LEGACY_ENDPOINT])
        for call in self.cloud._api_request.await_args_list:
            self.assertEqual(call.kwargs["data"]["modelNumber"], "0")
            self.assertNotIn("applianceId", call.kwargs["data"])
        fetch.assert_awaited_once()
        self.cloud.login.assert_not_awaited()

    async def test_blocked_both_references_never_download(self):
        self.cloud._api_request.side_effect = [
            {"url": "https://midea-files.amazonaws.com/a.lua", "fileName": "PRIVATE.lua"},
            {"url": "https://evil.example/b.lua", "fileName": None},
        ]
        with patch.object(audit, "download_definition", new=AsyncMock()) as fetch:
            r = await audit.audit_definition(self.cloud)
        self.assertEqual(len(r["attempts"]), 2)
        self.assertEqual([x["host_family"] for x in r["attempts"]], ["aws", "other_dns"])
        self.assertNotIn("PRIVATE", json.dumps(r))
        fetch.assert_not_awaited()
        self.cloud.login.assert_not_awaited()

    async def test_auth_failure_does_not_trigger_legacy(self):
        self.cloud._api_request.side_effect = RuntimeError("PRIVATE_SESSION")
        with self.assertRaises(RuntimeError):
            await audit.audit_definition(self.cloud)
        self.cloud._api_request.assert_awaited_once()
        self.cloud.login.assert_not_awaited()

    async def test_legacy_failure_keeps_first_evidence(self):
        self.cloud._api_request.side_effect = [
            {"url": "http://cdn.smartmidea.net/file.lua"},
            RuntimeError("PRIVATE_SESSION"),
        ]
        r = await audit.audit_definition(self.cloud)
        self.assertEqual(r["legacy_status"], "request_failed")
        self.assertEqual(r["url_rejection"], "non_https")
        self.assertNotIn("PRIVATE_SESSION", json.dumps(r))
        self.assertEqual(self.cloud._api_request.await_count, 2)

    async def test_debug_logger_stops_before_request(self):
        with patch.object(logging.getLogger("midealocal.cloud"), "isEnabledFor", return_value=True):
            with self.assertRaisesRegex(ValueError, "cloud_debug"):
                await audit.audit_definition(self.cloud)
        self.cloud._api_request.assert_not_awaited()

    async def test_dns_rejects_nonpublic_and_multicast(self):
        resolver = audit.PublicResolver()
        try:
            for address in ("127.0.0.1", "192.168.1.1", "169.254.169.254", "::1", "224.1.2.3"):
                with self.subTest(address=address), patch.object(
                    audit.ThreadedResolver, "resolve", new=AsyncMock(return_value=[{"host": address}])
                ):
                    with self.assertRaisesRegex(OSError, "nonpublic"):
                        await resolver.resolve("cdn.smartmidea.net")
            with patch.object(audit.ThreadedResolver, "resolve",
                              new=AsyncMock(return_value=[{"host": "8.8.8.8"}])):
                self.assertEqual(await resolver.resolve("cdn.smartmidea.net"), [{"host": "8.8.8.8"}])
        finally:
            await resolver.close()

    async def test_client_mode_does_not_relogin_or_send_frame(self):
        client = MideaCloudClient("test@example.invalid", "test", "NetHome Plus")
        client._cloud = self.cloud
        client._send = AsyncMock()
        client.connect = AsyncMock()
        with patch("_mcc_lua_audit_test.client.audit_definition", new=AsyncMock(
                return_value={"status": "static_source_audited", "physical_measurements": False})) as run:
            r = await client.diagnostic_read(1, audit.MODE)
        self.assertFalse(r["physical_measurements"])
        run.assert_awaited_once_with(self.cloud)
        client._send.assert_not_awaited()
        client.connect.assert_not_awaited()
        self.assertFalse(client._lock.locked())

    async def test_other_cloud_rejected(self):
        client = MideaCloudClient("test@example.invalid", "test", "Midea Air")
        client._cloud = self.cloud
        with self.assertRaisesRegex(CloudError, "requires NetHome Plus"):
            await client.diagnostic_read(1, audit.MODE)
        self.cloud._api_request.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
