"""Offline boundary/transport tests. No accounts, credentials or live calls."""

import datetime as dt
import json
import pathlib
import sys
import unittest
from unittest.mock import AsyncMock

TOOLS = pathlib.Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import cloud_new_transport as transport
from msmart import crc8
from msmart.device.AC import command as ac

KEY = b"0123456789abcdef"
IV = b"fedcba9876543210"
# Cross-implementation fixtures from the independently published reference
# MideaSecurity at 4fbb015b9c2fa9445e8f0448aa242f51a02621b3 (synthetic data).
TOKEN = "f0ecd64e0df3174474d5778591d055b443a728747a328485d12ac88dcf61c06b"
RANDOM = "fc44c9057f886d3dffc731c31b5f4d4d4f524e1e23462a2b551c4fd03bccd0ea"


def frame(payload):
    raw = bytes([0xAA, 11 + len(payload), 0xAC, 0, 0, 0, 0, 0, 0, 3])
    raw += payload + bytes([crc8.calculate(payload)])
    return raw + bytes([(-sum(raw[1:])) & 255])


def state_frame():
    payload = bytearray(19)
    payload[0], payload[1], payload[2], payload[3] = 0xC0, 1, (4 << 5) | 8, 102
    payload[11], payload[12] = 100, 60
    return frame(bytes(payload))


def group_frame():
    payload = bytearray(15)
    payload[0], payload[3], payload[4], payload[5] = 0xC1, 1, 42, 44
    payload[7], payload[8] = 5, 230
    payload[10:15] = bytes([76, 110, 50, 60, 75])
    return frame(bytes(payload))


def envelope(payload):
    header = bytearray(40)
    header[0:4] = b"\x5a\x5a\x01\x00"
    header[4:6] = (56 + len(payload)).to_bytes(2, "little")
    header[6] = 0x20
    return bytes(header) + payload + bytes(16)


def encrypted_reply(raw):
    return {"reply": transport._encrypt_text(transport._signed_csv(raw), KEY, IV)}


class FakeContent:
    def __init__(self, content):
        self.content = content

    async def iter_chunked(self, size):
        for offset in range(0, len(self.content), size):
            yield self.content[offset:offset + size]


class FakeResponse:
    def __init__(self, payload, status=200):
        self.status = status
        content = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.content = FakeContent(content)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class FakeSession:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []
        self.close = AsyncMock()

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        response = self.replies.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class CryptoAndFrameTests(unittest.TestCase):
    def test_reference_crypto_vectors_and_signing(self):
        self.assertEqual(transport._encrypt_text("-1,0,127,-128", KEY, IV),
                         "8753997cb0cc8279246c9d40a07b9c5f")
        self.assertEqual(transport._decrypt_text("8753997cb0cc8279246c9d40a07b9c5f", KEY, IV),
                         "-1,0,127,-128")
        self.assertEqual(transport._sign("/v1/user/login/id/get", {
            "loginAccount": "unit+test@example.invalid", "appId": "1017",
        }, transport.CLOUDS["NetHome Plus"][1]),
            "37347d4ebdef5ed993cfd41bf464d8276ea7826c64026fa6e8a4b6949c8728d3")

    def test_m0_fields_match_reference_wire_layout(self):
        payload = b"\xaa\x01\x02"
        wrapped = transport._wrap_m0(payload, 0x1122334455667788, 2,
                                    now=dt.datetime(2026, 12, 1, 10, 39, 20, 999000))
        self.assertEqual(wrapped[:26].hex(),
                         "5a5a01003b00200002000000e714270a010c1a14887766554433")
        self.assertEqual(wrapped[26:40], bytes(14))
        self.assertEqual(wrapped[40:-16], payload)
        self.assertEqual(wrapped[-16:], bytes(16))
        self.assertEqual(transport._unwrap_m0(wrapped), payload)

    def test_envelope_rejects_truncation_length_mismatch_and_flags(self):
        good = envelope(state_frame())
        bad_length = bytearray(good)
        bad_length[4] -= 1
        bad_flags = bytearray(good)
        bad_flags[3] = 1
        for raw in (b"", b"\x5a\x5a", good[:-1], bytes(bad_length), bytes(bad_flags)):
            with self.subTest(raw_length=len(raw)), self.assertRaises(transport.NewCloudError):
                transport._unwrap_m0(raw)

    def test_response_boundaries_padding_and_real_decoder(self):
        raw = state_frame()
        response = transport._decode_response(raw + bytes(8))
        self.assertIsInstance(response, ac.StateResponse)
        self.assertEqual(response.operational_mode, 4)  # Actual HEAT mapping.
        self.assertEqual(response.indoor_temperature, 25)
        bad_magic = bytes([0]) + raw[1:]
        bad_length = raw[:1] + bytes([raw[1] + 1]) + raw[2:]
        bad_checksum = raw[:-1] + bytes([raw[-1] ^ 1])
        for broken in (bad_magic, bad_length, bad_checksum, raw + b"\x01",
                       frame(b"\xc0\x01"), frame(b"\xc1\x00\x00\x01")):
            with self.subTest(size=len(broken)), self.assertRaises(transport.NewCloudError) as ctx:
                transport._decode_response(broken)
            self.assertNotIn(raw.hex(), str(ctx.exception))

    def test_signed_csv_does_not_wrap_out_of_range_values(self):
        self.assertEqual(transport._parse_signed_csv("-128,-1,0,127,255"),
                         bytes([128, 255, 0, 127, 255]))
        for data in ("256", "-129", "", "0," + ",0" * 4097):
            with self.subTest(data=data[:8]), self.assertRaises(ValueError):
                transport._parse_signed_csv(data)


class ClientTests(unittest.IsolatedAsyncioTestCase):
    def make_client(self):
        client = transport.NewCloudClient("test@example.invalid", "synthetic-password")
        self.assertEqual(client.region, "global")
        client._session_id, client._key, client._iv = "synthetic-session", KEY, IV
        client._appliances = {"123": {"name": "Test", "type": 0xAC, "online": True}}
        return client

    async def test_login_uses_new_endpoint_and_reference_session_keys(self):
        client = self.make_client()
        client._api_request = AsyncMock(side_effect=[
            {"loginId": "synthetic-login"},
            {"sessionId": "synthetic-session", "accessToken": TOKEN, "randomData": RANDOM},
        ])
        await client.login()
        self.assertEqual((client._key, client._iv), (KEY, IV))
        self.assertEqual(client._api_request.await_count, 2)
        self.assertEqual(client._api_request.await_args.args[0], "/v1/user/login/new")
        self.assertEqual(client._api_request.await_args.args[1]["encryptVersion"], "1")
        self.assertNotEqual(client._api_request.await_args.args[1]["password"], "synthetic-password")
        self.assertIsNone(client._appliances)

    async def test_invalid_key_material_does_not_leave_authenticated_client(self):
        client = self.make_client()
        client._api_request = AsyncMock(side_effect=[
            {"loginId": "synthetic-login"},
            {"sessionId": "secret-session", "accessToken": "secret-bad-token", "randomData": RANDOM},
        ])
        with self.assertRaises(transport.NewCloudError) as ctx:
            await client.login()
        self.assertEqual(ctx.exception.details, {"status": "decode_error", "stage": "session_keys"})
        self.assertIsNone(client._session_id)
        self.assertIsNone(client._key)

    async def test_appliance_list_is_filtered_and_checked(self):
        client = self.make_client()
        client._api_request = AsyncMock(return_value={"list": [{
            "id": "123", "type": "0xAC", "name": "Test", "onlineStatus": "1",
            "sn": "secret-serial", "unused": "secret-token",
        }]})
        result = await client.list_appliances()
        self.assertEqual(result, {"123": {"name": "Test", "type": 172, "online": True}})
        self.assertNotIn("secret", json.dumps(result))

    async def test_read_only_gate_and_membership_make_no_network_request(self):
        client = self.make_client()
        client._api_request = AsyncMock()
        class FakeState(ac.GetStateCommand):
            pass
        for command in (ac.SetStateCommand(), ac.ToggleDisplayCommand(),
                        ac.GetGroupDataCommand(2), ac.GetCapabilitiesCommand(),
                        FakeState(), b"\xaa"):
            with self.subTest(command=type(command).__name__), self.assertRaises(transport.NewCloudError):
                await client.send_read("123", command)
        with self.assertRaises(transport.NewCloudError):
            await client.send_read("999", ac.GetStateCommand())
        client._api_request.assert_not_awaited()

    async def test_queries_are_preserved_and_cannot_be_mutated_into_writes(self):
        client = self.make_client()
        client._api_request = AsyncMock(return_value=encrypted_reply(envelope(state_frame())))
        query = ac.GetStateCommand()
        query.tobytes = lambda: ac.SetStateCommand().tobytes()
        response = await client.send_read("123", query)
        self.assertIsInstance(response, ac.StateResponse)
        endpoint, data = client._api_request.await_args.args
        self.assertEqual(endpoint, "/v1/appliance/transparent/send/new")
        self.assertEqual(data["funId"], "0008")
        outgoing = transport._unwrap_m0(transport._parse_signed_csv(
            transport._decrypt_text(data["order"], KEY, IV)))
        self.assertEqual(len(outgoing), 34)  # msmart state query, not reference's 33 bytes.
        self.assertEqual(outgoing[9:12], b"\x03\x41\x81")
        client._api_request.assert_awaited_once()

    async def test_group_one_uses_real_decoder(self):
        client = self.make_client()
        client._api_request = AsyncMock(return_value=encrypted_reply(envelope(group_frame())))
        response = await client.send_read("123", ac.GetGroupDataCommand(1))
        self.assertIsInstance(response, ac.Group1Response)
        self.assertEqual(response.compressor_frequency, 42)
        self.assertEqual(response.discharge_pipe_temperature, 75)
        client._api_request.assert_awaited_once()

    async def test_missing_and_invalid_replies_are_not_reported_as_unsupported(self):
        client = self.make_client()
        for reply, status in (({}, "missing_reply"), ({"reply": 123}, "invalid_reply"),
                              ({"reply": "secret-not-hex"}, "decode_error")):
            client._api_request = AsyncMock(return_value=reply)
            with self.subTest(status=status), self.assertRaises(transport.NewCloudError) as ctx:
                await client.send_read("123", ac.GetStateCommand())
            self.assertEqual(ctx.exception.details["status"], status)
            self.assertNotIn("secret", json.dumps(ctx.exception.details))
            client._api_request.assert_awaited_once()

    async def test_request_errors_do_not_retry_follow_redirects_or_print_bodies(self):
        examples = [
            (FakeResponse({"errorCode": "3101", "msg": "secret-password"}), "cloud_error"),
            (FakeResponse(b"secret-redirect", status=307), "http_error"),
            (FakeResponse(b"secret-bad-json"), "invalid_json"),
            (RuntimeError("secret-network-url"), "network_error"),
            (TimeoutError("secret-timeout"), "timeout"),
            (FakeResponse({"errorCode": "0", "result": None}), "empty_api_result"),
        ]
        for reply, expected in examples:
            client = self.make_client()
            session = FakeSession([reply])
            client._session = session
            with self.subTest(expected=expected), self.assertRaises(transport.NewCloudError) as ctx:
                await client._api_request("/v1/user/login/id/get", {}, stage="login_id")
            self.assertEqual(ctx.exception.details["status"], expected)
            self.assertNotIn("secret", json.dumps(ctx.exception.details) + str(ctx.exception))
            self.assertEqual(len(session.calls), 1)
            self.assertFalse(session.calls[0][1]["allow_redirects"])
            await client.close()
            session.close.assert_awaited_once()

    async def test_request_limits_body_and_requires_structured_success(self):
        for payload, expected in ((b"x" * (transport._MAX_RESPONSE_BYTES + 1), "response_too_large"),
                                  ({"result": {}}, "invalid_api_result"),
                                  ({"errorCode": "0", "result": []}, "invalid_api_result")):
            client = self.make_client()
            client._session = FakeSession([FakeResponse(payload)])
            with self.subTest(expected=expected), self.assertRaises(transport.NewCloudError) as ctx:
                await client._api_request("/v1/user/login/id/get", {}, stage="login_id")
            self.assertEqual(ctx.exception.details["status"], expected)
            await client.close()

    async def test_only_known_region_hosts_are_allowed(self):
        self.assertEqual(transport.NewCloudClient("test", "test", region="default").region, "global")
        for region in ("http://example.invalid", "https://example.invalid", "uk"):
            with self.subTest(region=region), self.assertRaises(ValueError):
                transport.NewCloudClient("test", "test", region=region)


if __name__ == "__main__":
    unittest.main()
