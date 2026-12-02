"""Offline boundary/transport tests. No accounts, credentials or live calls."""

import datetime as dt
import json
import pathlib
import sys
import unittest
from unittest.mock import AsyncMock, patch

TOOLS = pathlib.Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import cloud_new_transport as transport
from msmart import crc8
from msmart.device.AC import command as ac
from msmart.lan import Security

KEY = b"0123456789abcdef"
IV = b"fedcba9876543210"
# Cross-implementation fixtures from the independently published reference
# MideaSecurity at 4fbb015b9c2fa9445e8f0448aa242f51a02621b3 (synthetic data).
TOKEN = "f0ecd64e0df3174474d5778591d055b443a728747a328485d12ac88dcf61c06b"
RANDOM = "fc44c9057f886d3dffc731c31b5f4d4d4f524e1e23462a2b551c4fd03bccd0ea"

# Fixed query fixtures: padded layouts independently serialized with msmart's
# CRC primitive and message ID 1; compact group 1 also matches the exact fixture
# in wuwentao/midea-lan 3d968ab1351e13b3efe5974baf5b30799ad4ea06.
KNOWN_QUERY_FIXTURES = {
    "state_lua": "aa20ac00000000000003418100ff0000000000000000000000000000000001abc4",
    "group1_compact": "aa11ac000000000000034121014100013c5f",
    "group4_lua": "aa20ac000000000000034121014400000000000000000000000000000000013653",
    "group4_compact": "aa11ac00000000000003412101440001098f",
    # Independently matched with midea-local 15.3.0 MessageQueryAppliance.
    "appliance_info": "aa1dac000000000000a00000000000000000000000000000000000000097",
    # Exact first/second capability queries from the reviewed private Lua.
    "capabilities_lua_first": "aa0eac00000000000303b501004d3d",
    "capabilities_lua_second": "aa0fac00000000000303b50101012166",
    # MideaUART eeea6c3e9b4474f067054592b435be1c4e466815:
    # StatusData.h query bodies and Frame.cpp header XOR, message ID 1.
    "state_uart": "aa21ac8d000000000003418100ff03ff000200000000000000000000000003016971",
    "group4_uart": "aa22ac8e000000000003412101440000000000000000000000000000000000040149ac",
    # citi94/midea-homekit-dongle 911e20f423d955fedfa0cd99a5bd89ac9f5415e1:
    # src/main.cpp GroupDataQuery, with CRC but no message ID.
    "group1_homekit": "aa1facb300000000000341210141000000000000000000000000000000004695",
    # TA2k/ioBroker.midea 465d738e489d1128d8ecfe327ea5461259784f04,
    # lib/midea/devices/ac.js refreshPowerUsage, sequence 1. Its source
    # constructor starts the counter at 1 and increments before sending;
    # the separate sequence-2 fixture below checks that first source call.
    "group4_iobroker": "aa12ac0000000000000341210144000101c2d4",
    # Exact upstream test/01_cmds.spec.js fixtures, node-mideahvac
    # c6c8f800bd78a19e7834b469d7d2443d5a9d4a9a; PV=3, no appended ID.
    "group4_nodered": "aa11ac00000000000303412101440001098c",
    "capabilities_nodered": "aa0eac00000000000303b501118eeb",
    # midea-local 3a44bc5c6a67e26d64690ffed3fb421830eaf336:
    # fixed compact group selectors and single known B1 property, ID 1.
    "group0_compact": "aa11ac000000000000034121014000019705",
    "group3_compact": "aa11ac000000000000034121014300017326",
    "humidity_b1": "aa10ac00000000000003b1011500012c4d",
    "louver_vertical_b1": "aa10ac00000000000003b101090001dda8",
}
KNOWN_QUERY_SHAPES = {
    "state_lua": ("lua_body_22", 0, 3, True, 0),
    "group1_compact": ("compact_body_7", 0, 3, True, 0),
    "group4_lua": ("lua_body_22", 0, 3, True, 0),
    "group4_compact": ("compact_body_7", 0, 3, True, 0),
    "appliance_info": ("appliance_info_body_19", 0, 0xA0, False, 0),
    "capabilities_lua_first": ("lua_b5_first", 3, 3, True, 0),
    "capabilities_lua_second": ("lua_b5_second", 3, 3, True, 0),
    "state_uart": ("uart_state_body_23", 0, 3, True, 0x8D),
    "group1_homekit": ("homekit_group1_body_21", 0, 3, True, 0xB3),
    "group4_uart": ("uart_group4_body_24", 0, 3, True, 0x8E),
    "group4_iobroker": ("iobroker_group4_body_8", 0, 3, True, 0),
    "group4_nodered": ("nodered_group4_body_7", 3, 3, True, 0),
    "capabilities_nodered": ("nodered_b5_first", 3, 3, True, 0),
    "group0_compact": ("compact_body_7", 0, 3, True, 0),
    "group3_compact": ("compact_body_7", 0, 3, True, 0),
    "humidity_b1": ("b1_single_property_body_6", 0, 3, True, 0),
    "louver_vertical_b1": ("b1_single_property_body_6", 0, 3, True, 0),
}


def aa_frame(body, *, protocol_version=0, message_type=3):
    raw = bytes([0xAA, 10 + len(body), 0xAC, 0, 0, 0, 0, 0,
                 protocol_version, message_type]) + body
    return raw + bytes([(-sum(raw[1:])) & 255])


def frame(payload, *, protocol_version=0, message_type=3):
    return aa_frame(payload + bytes([crc8.calculate(payload)]),
                    protocol_version=protocol_version, message_type=message_type)


def appliance_info_frame(protocol_version=8, body=b"SYNTHETIC-PRIVATE-SERIAL"):
    return aa_frame(body, protocol_version=protocol_version, message_type=0xA0)


def capabilities_frame(energy=4, *, protocol_version=3):
    # Two declared TLVs: energy enum and modes enum; then [more flag, msg ID].
    return frame(bytes([0xB5, 2, 0x16, 2, 1, energy, 0x14, 2, 1, 1, 1, 42]),
                 protocol_version=protocol_version)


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


def group4_frame(group=0x44):
    payload = bytearray(19)
    payload[0], payload[3] = 0xC1, group
    payload[4:8] = bytes([1, 2, 3, 4])
    payload[8:12] = bytes([0x11, 0x22, 0x33, 0x44])
    payload[12:16] = bytes([5, 6, 7, 8])
    payload[16:19] = bytes([1, 0x23, 0x45])
    return frame(bytes(payload))


def group0_frame(group=0x40):
    # Synthetic complete time counters: BE days, hour, minute, second.
    return frame(bytes([0xC1, 0x21, 1, group,
                        0, 1, 2, 3, 4,
                        0, 0, 5, 6, 7,
                        0, 0, 1, 2, 3]))


def group3_frame(group=0x43, speed=106):
    # The source capture in midea-local PR736 has raw byte10=106 and group03.
    return frame(bytes([0xC1, 0x21, 1, group, 0, 0, 0, 0, 0, 8, speed]))


def property_frame(tag=0x0015, value=b"\x2c", status=0):
    # A single-property form using the humidity TLV documented in
    # https://github.com/wuwentao/midea_ac_lan/issues/102, with trailing ID 0.
    return frame(bytes([0xB1, 1, tag & 255, tag >> 8, status, len(value)]) + value + b"\x00")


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
    def test_shared_frame_builder_keeps_the_closed_read_allowlist(self):
        class FakeKnown(transport.KnownReadCommand):
            pass
        for value in (b"\xaa", bytearray(state_frame()), ac.SetStateCommand(),
                      ac.GetGroupDataCommand(2), ac.GetCapabilitiesCommand(),
                      FakeKnown("state_lua")):
            with self.subTest(kind=type(value).__name__), self.assertRaises(transport.NewCloudError):
                transport.read_command_frame(value)
        command = ac.GetStateCommand()
        command.tobytes = lambda: (_ for _ in ()).throw(AssertionError("instance encoder used"))
        raw = transport.read_command_frame(command)
        self.assertEqual(raw[8:11], b"\x00\x03\x41")
        with patch.object(transport.secrets, "randbelow", return_value=0):
            for variant, expected in KNOWN_QUERY_FIXTURES.items():
                self.assertEqual(transport.read_command_frame(
                    transport.KnownReadCommand(variant)).hex(), expected)

    def test_udp_derivations_match_the_pinned_upstream_for_both_endians(self):
        for identifier in (1, 123, 0x123456789ABC, 2**48 - 1):
            for endian in ("little", "big"):
                with self.subTest(identifier=identifier, endian=endian):
                    self.assertEqual(transport._lan_udpid(str(identifier), endian),
                                     Security.udpid(identifier.to_bytes(6, endian)).hex())

    def test_private_lan_credential_record_rejects_bad_shapes_and_redacts_repr(self):
        for length in (1, 32, 64, 96, transport.MAX_LAN_TOKEN_BYTES):
            record = transport.LanCredentials("123", "little", b"\xA7" * length, b"\xD3" * 32)
            self.assertEqual(str(record), "LanCredentials(<redacted>)")
            self.assertEqual(repr((record,)), "(LanCredentials(<redacted>),)")
            with self.assertRaises((AttributeError, TypeError)):
                record.token = b"replaced"
            with self.assertRaises(TypeError):
                json.dumps(record)
        for args in (("00123", "little", b"x", bytes(32)),
                     (str(2**48), "little", b"x", bytes(32)),
                     ("123", "other", b"x", bytes(32)),
                     ("123", "big", b"", bytes(32)),
                     ("123", "big", bytes(1025), bytes(32)),
                     ("123", "big", bytearray(b"x"), bytes(32)),
                     ("123", "big", b"x", bytes(16))):
            with self.assertRaisesRegex(ValueError, "^Invalid LAN credential record$"):
                transport.LanCredentials(*args)

    def test_known_query_shapes_match_independent_fixtures(self):
        with patch.object(transport.secrets, "randbelow", return_value=0):
            for variant, expected in KNOWN_QUERY_FIXTURES.items():
                with self.subTest(variant=variant):
                    command = transport.KnownReadCommand(variant)
                    raw = command.tobytes()
                    self.assertEqual(raw.hex(), expected)
                    self.assertEqual(raw[1] + 1, len(raw))
                    shape, pv, message_type, body_crc, sync = KNOWN_QUERY_SHAPES[variant]
                    self.assertEqual(raw[2:10], bytes([0xAC, sync, 0, 0, 0, 0, pv, message_type]))
                    if body_crc:
                        self.assertEqual(raw[-2], crc8.calculate(raw[10:-2]))
                    else:
                        self.assertEqual(raw[10:-1], bytes(19))
                    self.assertEqual(raw[-1], (-sum(raw[1:-1])) & 255)
                    self.assertEqual(command.request_length, len(raw))
                    self.assertEqual(command.source_shape, shape)
        # The Lua C0 is intentionally shorter than the existing msmart C0.
        self.assertEqual(len(bytes.fromhex(KNOWN_QUERY_FIXTURES["state_lua"])), 33)
        self.assertEqual(len(ac.GetStateCommand().tobytes()), 34)

    def test_iobroker_sequence_two_matches_the_sources_first_query(self):
        # Upstream _setMessageId starts at 1 and _nextSetMessageId increments
        # before serializing. Our bounded random ID keeps that field variable
        # without importing the stateful poller, and can reproduce its seq=2.
        with patch.object(transport.secrets, "randbelow", return_value=1):
            raw = transport.read_command_frame(transport.KnownReadCommand("group4_iobroker"))
        self.assertEqual(raw.hex(), "aa12ac00000000000003412101440001022075")
        self.assertEqual(raw[16], 2)

    def test_known_query_selector_has_no_arbitrary_frame_or_group(self):
        for variant in (None, True, 1, b"state_lua", [], {}, "", "group1_lua",
                        "group7", "display", "b0", "b1", "state_lua ",
                        "group2_homekit", "group7_uart", "capabilities_uart",
                        "group4_iobroker ", "capabilities_nodered_second",
                        "group2_compact", "group7_compact", "error_b1",
                        "temperature_b1", "property_scan", "louver_vertical_b0"):
            with self.subTest(variant=repr(variant)), self.assertRaises(ValueError):
                transport.KnownReadCommand(variant)

    def test_padded_ids_do_not_change_the_query_and_compact_has_no_id(self):
        for variant in ("state_lua", "group4_lua", "state_uart",
                        "group4_uart", "group4_iobroker", "humidity_b1", "louver_vertical_b1"):
            with self.subTest(variant=variant):
                with patch.object(transport.secrets, "randbelow", return_value=0):
                    first = transport.KnownReadCommand(variant).tobytes()
                with patch.object(transport.secrets, "randbelow", return_value=253):
                    last = transport.KnownReadCommand(variant).tobytes()
                self.assertEqual(first[:-3], last[:-3])
                self.assertEqual((first[-3], last[-3]), (1, 254))
                self.assertEqual(last[-2], crc8.calculate(last[10:-2]))
                self.assertEqual(last[-1], (-sum(last[1:-1])) & 255)
        with patch.object(transport.secrets, "randbelow", side_effect=AssertionError("no ID")):
            for variant in ("group1_compact", "group4_compact", "appliance_info",
                            "capabilities_lua_first", "capabilities_lua_second",
                            "group1_homekit", "group4_nodered", "capabilities_nodered",
                            "group0_compact", "group3_compact"):
                self.assertEqual(transport.KnownReadCommand(variant).tobytes().hex(),
                                 KNOWN_QUERY_FIXTURES[variant])

    def test_group0_counters_are_complete_raw_components_with_unverified_meaning(self):
        expected = {
            "electrify_days_raw": 1, "electrify_hours_raw": 2,
            "electrify_minutes_raw": 3, "electrify_seconds_raw": 4,
            "total_operating_days_raw": 0, "total_operating_hours_raw": 5,
            "total_operating_minutes_raw": 6, "total_operating_seconds_raw": 7,
            "current_operating_days_raw": 0, "current_operating_hours_raw": 1,
            "current_operating_minutes_raw": 2, "current_operating_seconds_raw": 3,
        }
        for group in (0x00, 0x40):
            response = transport._decode_response(group0_frame(group), expected_variant="group0_compact")
            result = transport.diagnostic_read_values(response)
            self.assertEqual(result["values"], expected)
            self.assertEqual(result["observation"], "received")
            self.assertFalse(result["units_verified"])
            self.assertFalse(result["counter_semantics_verified"])
        payload = group0_frame()[10:-2]
        for length in range(19):
            with self.subTest(length=length), self.assertRaises(transport.NewCloudError):
                transport._decode_response(frame(payload[:length]), expected_variant="group0_compact")
        for offset, limit in ((6, 24), (7, 60), (8, 60), (11, 24), (12, 60),
                              (13, 60), (16, 24), (17, 60), (18, 60)):
            changed = bytearray(payload)
            changed[offset] = limit
            response = transport._decode_response(frame(changed), expected_variant="group0_compact")
            result = transport.diagnostic_read_values(response)
            self.assertEqual(result["observation"], "invalid_value")
            self.assertEqual(result["status_detail"], "counter_component_out_of_range")
            self.assertFalse(result["counter_semantics_verified"])
            self.assertNotIn("compressor_runtime", result["values"])

    def test_group3_has_minimum_length_and_explicit_raw_rpm_interpretation(self):
        for group in (0x03, 0x43):
            for raw in (0, 39, 106, 255):
                response = transport._decode_response(group3_frame(group, raw),
                                                      expected_variant="group3_compact")
                result = transport.diagnostic_read_values(response)
                self.assertEqual(result["values"], {
                    "outdoor_fan_speed_raw": raw,
                    "outdoor_fan_speed_source_rpm": raw * 8,
                })
                self.assertEqual(result["rpm_interpretation"],
                                 "source_derived_unverified_actual_vs_target")
                self.assertFalse(result["units_verified"])
        payload = group3_frame()[10:-2]
        for length in range(11):
            with self.subTest(length=length), self.assertRaises(transport.NewCloudError):
                transport._decode_response(frame(payload[:length]), expected_variant="group3_compact")
        for variant, reply in (("group3_compact", group3_frame(0xC3)),
                               ("group0_compact", group0_frame(0xC0))):
            with self.assertRaises(transport.NewCloudError):
                transport._decode_response(reply, expected_variant=variant)

    def test_b1_values_status_empty_and_sentinels_are_distinct(self):
        for value in (1, 44, 100):
            response = transport._decode_response(property_frame(value=bytes([value])),
                                                  expected_variant="humidity_b1")
            result = transport.diagnostic_read_values(response)
            self.assertEqual(result["observation"], "received")
            self.assertEqual(result["values"], {"indoor_humidity_percent": value})
        for value, expected in ((0, "missing"), (255, "missing"),
                                (101, "invalid_value"), (254, "invalid_value")):
            response = transport._decode_response(property_frame(value=bytes([value])),
                                                  expected_variant="humidity_b1")
            result = transport.diagnostic_read_values(response)
            self.assertEqual(result["observation"], expected)
            self.assertNotIn("indoor_humidity_percent", result["values"])
        for variant, tag in (("humidity_b1", 0x15), ("louver_vertical_b1", 9)):
            for raw in (frame(b"\xb1\x00\x00"), property_frame(tag, b"")):
                result = transport.diagnostic_read_values(
                    transport._decode_response(raw, expected_variant=variant))
                self.assertEqual(result["observation"], "missing")
                self.assertEqual(result["values"], {})
            for status in (1, 0x10, 255):
                for data in (b"", b"\x2c", b"private-extra-value"):
                    result = transport.diagnostic_read_values(transport._decode_response(
                        property_frame(tag, data, status), expected_variant=variant))
                    self.assertEqual(result["observation"], "device_status")
                    self.assertEqual(result["device_status_code"], status)
                    self.assertEqual(result["values"], {})
                    self.assertNotIn("private", json.dumps(result))
        for value in (0, 30, 255):
            result = transport.diagnostic_read_values(transport._decode_response(
                property_frame(9, bytes([value])), expected_variant="louver_vertical_b1"))
            self.assertEqual(result["values"], {"louver_vertical_raw": value})
            self.assertNotIn("degrees", json.dumps(result))

    def test_b1_rejects_wrong_tags_counts_tlvs_and_trailers(self):
        valid = property_frame()[10:-2]
        # Complete but unrequested properties, even if they have error status.
        bad_payloads = [property_frame(tag, status=status)[10:-2]
                        for tag in (9, 0x003F, 0x007E, 0x0215)
                        for status in (0, 0x10)]
        bad_payloads.extend(valid[:length] for length in range(len(valid)))
        bad_payloads.extend((
            b"\xb1\x00", b"\xb1\x00\x00\x00",  # Missing/extra count0 trailer.
            valid + b"\x00", valid + b"\x01",  # Extra bytes beyond the single ID.
            b"\xb1\x02" + valid[2:-1] * 2 + b"\x00",  # Duplicate TLV.
            b"\xb1\x02" + valid[2:-1] + property_frame(9)[12:-3] + b"\x00",
            property_frame(value=b"\x01\x02")[10:-2],  # Success must be one byte.
            bytes([0xB1, 1, 0x15, 0, 0x10, 5, 1, 0]),  # Truncated failed TLV.
        ))
        # The published capture proves the TLV/trailing-ID structure and CRC;
        # its six properties are intentionally outside our single-tag policy.
        capture = bytes.fromhex("b106420000010118000000150000012c1700000164330200004b0000000035")
        self.assertEqual(crc8.calculate(capture[:-1]), capture[-1])
        bad_payloads.append(capture[:-1])
        for payload in bad_payloads:
            with self.subTest(payload=payload.hex()), self.assertRaises(transport.NewCloudError):
                transport._decode_response(frame(payload), expected_variant="humidity_b1")

    def test_diagnostic_crc_checksum_and_public_projection_are_independent(self):
        examples = {
            "group0_compact": group0_frame(), "group3_compact": group3_frame(),
            "humidity_b1": property_frame(), "louver_vertical_b1": property_frame(9),
        }
        for variant, raw in examples.items():
            with self.subTest(variant=variant):
                payload = raw[10:-2]
                # Both documented payload integrity forms remain accepted.
                for check in (crc8.calculate(payload), (-sum(payload)) & 255):
                    checked = aa_frame(payload + bytes([check]))
                    response = transport._decode_response(checked, expected_variant=variant)
                    self.assertIs(type(response), transport.DiagnosticReadResponse)
                    self.assertEqual(response.id, payload[0])
                    self.assertEqual(response.payload, payload)
                    self.assertEqual(response.query_variant, variant)
                    self.assertEqual(transport.response_metadata(response)["frame_length"], len(checked))
                wrong = next(byte for byte in range(256)
                             if byte not in (crc8.calculate(payload), (-sum(payload)) & 255))
                with self.assertRaises(transport.NewCloudError):
                    transport._decode_response(aa_frame(payload + bytes([wrong])), expected_variant=variant)
                with self.assertRaises(transport.NewCloudError):
                    transport._decode_response(raw[:-1] + bytes([raw[-1] ^ 1]), expected_variant=variant)
                with self.assertRaises(transport.NewCloudError):
                    transport._decode_response(raw + b"\x01", expected_variant=variant)
                response = transport._decode_response(raw + bytes(8), expected_variant=variant)
                first = transport.diagnostic_read_values(response)
                first["values"]["extra_private_field"] = "private-secret"
                second = transport.diagnostic_read_values(response)
                self.assertNotIn("private", json.dumps(second))
                self.assertNotIn("payload=", repr(response))
                self.assertNotIn("payload", second)
                self.assertNotIn("frame", second)
                with self.assertRaises((AttributeError, TypeError)):
                    response.observation = "replaced"
        for response in (None, {}, transport._decode_response(state_frame())):
            with self.assertRaises(ValueError):
                transport.diagnostic_read_values(response)

    def test_metadata_belongs_to_verified_response_and_is_a_fresh_copy(self):
        raw = bytearray(state_frame())
        raw[8] = 8
        raw[-1] = (-sum(raw[1:-1])) & 255
        response = transport._decode_response(bytes(raw) + bytes(8))
        expected = {"protocol_version": 8, "message_type": 3, "frame_length": len(raw)}
        self.assertEqual(transport.response_metadata(response), expected)
        exported = transport.response_metadata(response)
        exported["protocol_version"] = 255
        self.assertEqual(transport.response_metadata(response), expected)
        with self.assertRaises((AttributeError, TypeError)):
            response._cloud_read_metadata.protocol_version = 255
        for absent in (None, {}, ac.StateResponse(state_frame()[10:-2])):
            self.assertEqual(transport.response_metadata(absent), {})
        response._cloud_read_metadata = {"protocol_version": 255, "token": "secret"}
        self.assertEqual(transport.response_metadata(response), {})

    def test_appliance_info_retains_only_header_metadata_and_length(self):
        secret = b"PRIVATE-SERIAL-MAC-SUBTYPE-DO-NOT-REPORT"
        raw = appliance_info_frame(8, secret)
        response = transport._decode_response(raw, expected_variant="appliance_info")
        self.assertIs(type(response), transport.ApplianceInfoResponse)
        self.assertIsNone(response.id)
        self.assertEqual(response.payload_length, len(secret))
        self.assertFalse(hasattr(response, "payload"))
        self.assertEqual(transport.response_metadata(response), {
            "protocol_version": 8, "message_type": 0xA0, "frame_length": len(raw)})
        for rendered in (repr(response), json.dumps(transport.response_metadata(response))):
            self.assertNotIn(secret.decode(), rendered)
            self.assertNotIn(secret.hex(), rendered)
        for index in range(len(raw)):
            broken = bytearray(raw)
            broken[index] ^= 1
            with self.subTest(index=index), self.assertRaises(transport.NewCloudError):
                transport._decode_response(bytes(broken), expected_variant="appliance_info")

    def test_a0_without_payload_crc_is_exclusive_to_the_appliance_info_read(self):
        with self.assertRaises(transport.NewCloudError):
            transport._decode_response(appliance_info_frame())
        for raw in (state_frame(), capabilities_frame(),
                    aa_frame(b"\xb5\x00", protocol_version=3)):
            with self.subTest(size=len(raw)), self.assertRaises(transport.NewCloudError):
                transport._decode_response(raw, expected_variant="appliance_info")
        # A B5 frame with only an outer checksum cannot bypass its payload CRC.
        with self.assertRaises(transport.NewCloudError):
            transport._decode_response(aa_frame(b"\xb5\x01\x16\x02\x01\x04", protocol_version=3))
        wrong_device = bytearray(appliance_info_frame())
        wrong_device[2] = 0xCC
        wrong_device[-1] = (-sum(wrong_device[1:-1])) & 255
        with self.assertRaises(transport.NewCloudError):
            transport._decode_response(bytes(wrong_device), expected_variant="appliance_info")

    def test_b5_reports_present_declarations_not_measurements_or_defaults(self):
        response = transport._decode_response(capabilities_frame())
        self.assertIs(type(response), transport.CapabilitiesDeclarationResponse)
        self.assertEqual(response.id, 0xB5)
        self.assertEqual(response.payload_length, 12)
        self.assertFalse(hasattr(response, "payload"))
        declarations = transport.capability_declarations(response)
        self.assertEqual(declarations, {
            "capability_ids": [0x0216, 0x0214],
            "raw_enums": {"0x0216": 4, "0x0214": 1},
            "declared_support": {
                "energy_stats": True, "energy_setting": False, "energy_bcd": False,
                "heat_mode": True, "cool_mode": True, "dry_mode": True, "auto_mode": True,
            },
            "additional_capabilities": True,
        })
        self.assertEqual(transport.response_metadata(response)["protocol_version"], 3)
        self.assertNotIn("power", declarations)
        self.assertNotIn("energy_kwh", declarations)
        declarations["raw_enums"]["0x0216"] = 0
        self.assertEqual(transport.capability_declarations(response)["raw_enums"]["0x0216"], 4)
        # Empty capabilities carry no assertion about absent energy, fan or modes.
        for trailer, more in ((b"", None), (b"\x01", None), (b"\x00\x01", False)):
            empty = transport._decode_response(frame(b"\xb5\x00" + trailer))
            self.assertEqual(transport.capability_declarations(empty), {
                "capability_ids": [], "raw_enums": {}, "declared_support": {},
                "additional_capabilities": more,
            })
        unknown_enum = transport._decode_response(capabilities_frame(255))
        decoded = transport.capability_declarations(unknown_enum)
        self.assertEqual(decoded["raw_enums"]["0x0216"], 255)
        self.assertNotIn("energy_stats", decoded["declared_support"])

    def test_b5_validates_all_tlvs_before_exposing_any_energy_declaration(self):
        energy = b"\x16\x02\x01\x04"
        invalid = (
            b"\xb5", b"\xb5\x01", b"\xb5\x01\x16\x02",  # Missing count/header.
            b"\xb5\x01\x16\x02\x01",  # Declared byte is missing.
            b"\xb5\x02" + energy,  # Second declared TLV is absent.
            b"\xb5\x02" + energy + energy,  # Ambiguous duplicate ID.
            b"\xb5\x01\x16\x02\x00",  # Empty known enum is not zero.
            b"\xb5\x01\x16\x02\x02\x04\x00",  # Extended enum not guessed.
            b"\xb5\x01" + energy + b"\x00\x00\x00",  # Unknown trailer form.
            b"\xb5\x02" + energy + b"\x99\x99\x04\x00",  # Later unknown TLV truncated.
        )
        for payload in invalid:
            with self.subTest(payload_length=len(payload)), self.assertRaises(transport.NewCloudError) as ctx:
                transport._decode_response(frame(payload))
            self.assertEqual(transport.response_metadata(ctx.exception), {})
            self.assertNotIn("energy", json.dumps(ctx.exception.details))
        with self.assertRaises(ValueError):
            transport.capability_declarations(transport._decode_response(state_frame()))

    def test_b5_discards_unknown_values_and_checks_crc_even_when_outer_sum_is_valid(self):
        secret = b"SYNTHETIC-SECRET-NOT-A-CAPABILITY"
        payload = b"\xb5\x02\x99\x99" + bytes([len(secret)]) + secret + b"\x16\x02\x01\x04"
        with patch.object(ac.Response, "construct", side_effect=AssertionError("no general decoder")):
            response = transport._decode_response(frame(payload))
        declarations = transport.capability_declarations(response)
        self.assertEqual(declarations["capability_ids"], [0x0216])
        self.assertEqual(declarations["raw_enums"], {"0x0216": 4})
        for rendered in (repr(response), json.dumps(declarations)):
            self.assertNotIn(secret.decode(), rendered)
            self.assertNotIn(secret.hex(), rendered)
            self.assertNotIn("39321", rendered)  # Unknown 0x9999 tag omitted too.
        broken = bytearray(capabilities_frame())
        broken[15] ^= 1
        broken[-1] = (-sum(broken[1:-1])) & 255
        with self.assertRaises(transport.NewCloudError) as ctx:
            transport._decode_response(bytes(broken))
        self.assertEqual(ctx.exception.details["status"], "decode_error")
        with self.assertRaises(transport.NewCloudError):
            transport._decode_response(frame(b"\xb5\x00", message_type=5))

    def test_group4_length_is_checked_before_library_parser(self):
        with patch.object(ac.Response, "construct") as decoder:
            for length in range(4, 19):
                payload = bytearray(length)
                payload[0], payload[3] = 0xC1, 0x44
                with self.subTest(length=length), self.assertRaises(transport.NewCloudError) as ctx:
                    transport._decode_response(frame(bytes(payload)))
                self.assertEqual(ctx.exception.details,
                                 {"status": "invalid_frame", "stage": "protocol"})
            decoder.assert_not_called()

    def test_group4_corruption_crc_and_padding_are_validated(self):
        raw = group4_frame()
        for index in range(len(raw)):
            broken = bytearray(raw)
            broken[index] ^= 1
            with self.subTest(index=index), self.assertRaises(transport.NewCloudError):
                transport._decode_response(bytes(broken))
        # Recompute the outer checksum after a measurement-byte change; the
        # unchanged inner CRC must still prevent accepting corrupted telemetry.
        broken = bytearray(raw)
        broken[14] ^= 1
        broken[-1] = (-sum(broken[1:-1])) & 255
        with self.assertRaises(transport.NewCloudError) as ctx:
            transport._decode_response(bytes(broken))
        self.assertEqual(ctx.exception.details["status"], "decode_error")
        self.assertIsInstance(transport._decode_response(raw + bytes(8)), ac.Group4Response)
        with self.assertRaises(transport.NewCloudError):
            transport._decode_response(raw + b"\x01")

    def test_raw_group4_is_whitelisted_and_has_no_inferred_units(self):
        expected = {
            "total_energy_bytes_be": [1, 2, 3, 4],
            "total_energy_raw_be32": 16909060,
            "current_energy_bytes_be": [5, 6, 7, 8],
            "current_energy_raw_be32": 84281096,
            "power_bytes_be": [1, 35, 69],
            "power_raw_be24": 74565,
        }
        for group in (0x04, 0x44):
            response = transport._decode_response(group4_frame(group))
            self.assertIs(type(response), ac.Group4Response)
            response.real_time_power = -999  # Scaled properties are never read.
            response.private_token = "secret-not-a-measurement"
            with self.subTest(group=group):
                result = transport.raw_group4_measurements(response)
                self.assertEqual(result, expected)
                self.assertNotIn("secret", json.dumps(result))
        for response in (None, {}, transport._decode_response(state_frame()),
                         transport._decode_response(group_frame())):
            with self.subTest(response_type=type(response).__name__), self.assertRaises(ValueError):
                transport.raw_group4_measurements(response)
        for body in (b"\xc1\x00\x00\x44", b"\xc0\x00\x00\x44" + bytes(15),
                     b"\xc1\x00\x00\x41" + bytes(15)):
            response = transport._decode_response(group4_frame())
            response._payload = body
            with self.subTest(size=len(body)), self.assertRaises(ValueError):
                transport.raw_group4_measurements(response)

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
        self.assertEqual(result, {"123": {
            "name": "Test", "type": 172, "online": True, "model_number": None}})
        self.assertNotIn("secret", json.dumps(result))

    async def test_model_number_is_only_the_explicit_numeric_api_field(self):
        client = self.make_client()
        cases = ((12877, 12877), ("0012877", 12877), (0, 0), ("0", 0),
                 (None, None), (True, None), (False, None), (-1, None),
                 (12.0, None), (" 12877", None), ("１２８７７", None),
                 ("private-serial", None), (str(2**64), None), (2**64, None))
        items = [{"id": str(index + 1), "type": "0xAC", "modelNumber": value,
                  "model": "private-model-fallback", "SN": "private-SN",
                  "sn": "private-sn", "ip": "private-ip", "mac": "private-mac"}
                 for index, (value, _) in enumerate(cases)]
        items.append({"id": "99", "type": "0xAC", "model": "12877"})
        client._api_request = AsyncMock(return_value={"list": items})
        result = await client.list_appliances()
        for index, (_, expected) in enumerate(cases):
            self.assertEqual(result[str(index + 1)]["model_number"], expected)
        self.assertIsNone(result["99"]["model_number"])
        self.assertNotIn("private", json.dumps(result))

    async def test_returned_appliance_list_cannot_grant_credential_membership(self):
        client = self.make_client()
        client._api_request = AsyncMock(return_value={"list": [
            {"id": "123", "type": "0xAC"}, {"id": "456", "type": "0xDB"},
        ]})
        result = await client.list_appliances()
        result["789"] = dict(result["123"])
        result["456"]["type"] = 0xAC
        client._api_request.reset_mock()
        for identifier, expected in (("789", "appliance_not_listed"), ("456", "unsupported_appliance")):
            with self.assertRaises(transport.NewCloudError) as ctx:
                await client.get_lan_credentials(identifier)
            self.assertEqual(ctx.exception.details["status"], expected)
        client._api_request.assert_not_awaited()

    async def test_lan_credentials_use_same_session_and_stop_at_first_matching_pair(self):
        client = transport.NewCloudClient("test@example.invalid", "synthetic-password")
        token, key = "a7" * 64, "d3" * 32
        udpid = Security.udpid((123).to_bytes(6, "little")).hex()
        client._session = FakeSession([
            FakeResponse({"errorCode": 0, "result": {"loginId": "synthetic-login"}}),
            FakeResponse({"errorCode": 0, "result": {
                "sessionId": "synthetic-session", "accessToken": TOKEN, "randomData": RANDOM}}),
            FakeResponse({"errorCode": 0, "result": {"list": [
                {"id": "123", "type": "0xAC", "modelNumber": "12877"}]}}),
            FakeResponse({"errorCode": 0, "result": {"tokenlist": [
                {"udpId": "0" * 32, "token": "foreign-not-hex", "key": "foreign-not-hex"},
                {"udpId": udpid.upper(), "token": token.upper(), "key": key.upper()},
            ]}}),
        ])
        await client.login()
        appliances = await client.list_appliances()
        result = await client.get_lan_credentials("123")
        self.assertEqual(len(result), 1)
        record = result[0]
        self.assertIs(type(record), transport.LanCredentials)
        self.assertEqual((record.appliance_id, record.endian), ("123", "little"))
        self.assertEqual((record.token, record.key), (bytes.fromhex(token), bytes.fromhex(key)))
        self.assertEqual(appliances["123"]["model_number"], 12877)
        self.assertEqual(client.api_request_count, 4)  # Two login calls, list, token.
        self.assertEqual(client.lan_credential_request_count, 1)
        url, request = client._session.calls[-1]
        self.assertEqual(url, "https://mapp.appsmb.com/v1/iot/secure/getToken")
        self.assertEqual(request["data"]["sessionId"], "synthetic-session")
        self.assertEqual(request["data"]["applianceCodes"], "123")
        self.assertEqual(request["data"]["udpid"], udpid)
        self.assertEqual(request["data"]["appId"], "1017")
        self.assertNotIn("password", request["data"])
        self.assertFalse(request["allow_redirects"])
        self.assertNotIn(token, repr(result))
        self.assertNotIn(key, repr(result))
        self.assertNotIn(udpid, repr(result))
        with self.assertRaises(transport.NewCloudError):
            await client.get_lan_credentials("123")
        self.assertEqual(client.api_request_count, 4)
        await client.close()
        self.assertEqual(client.api_request_count, 4)
        self.assertEqual(client.lan_credential_request_count, 1)

    async def test_second_udp_derivation_is_used_only_after_no_matching_entry(self):
        client = self.make_client()
        little = Security.udpid((123).to_bytes(6, "little")).hex()
        big = Security.udpid((123).to_bytes(6, "big")).hex()
        client._api_request = AsyncMock(side_effect=[
            {"tokenlist": [{"udpId": big, "token": "a7" * 64, "key": "d3" * 32}]},
            {"tokenlist": [{"udpId": big, "token": "a7" * 64, "key": "d3" * 32}]},
        ])
        result = await client.get_lan_credentials(123)
        self.assertEqual(result[0].endian, "big")
        self.assertEqual(client.lan_credential_request_count, 2)
        self.assertEqual([call.args for call in client._api_request.await_args_list], [
            ("/v1/iot/secure/getToken", {"udpid": little, "applianceCodes": "123"}),
            ("/v1/iot/secure/getToken", {"udpid": big, "applianceCodes": "123"}),
        ])

    async def test_no_matching_credentials_is_empty_and_never_uses_saved_defaults(self):
        client = self.make_client()
        client._api_request = AsyncMock(return_value={"tokenlist": []})
        self.assertEqual(await client.get_lan_credentials("123"), ())
        self.assertEqual(client.lan_credential_request_count, 2)
        client._api_request.assert_awaited()
        with self.assertRaises(transport.NewCloudError):
            await client.get_lan_credentials("123")
        self.assertEqual(client._api_request.await_count, 2)
        # A symmetric six-byte ID produces one distinct UDP ID, not a retry.
        client = self.make_client()
        symmetric = str(0x010000000001)
        client._appliances = {symmetric: {"type": 0xAC}}
        client._api_request = AsyncMock(return_value={"tokenlist": []})
        self.assertEqual(await client.get_lan_credentials(symmetric), ())
        self.assertEqual(client.lan_credential_request_count, 1)

    async def test_credential_gate_rejects_other_accounts_apps_regions_and_devices_before_http(self):
        cases = (
            ({"_cloud_name": "Midea Air"}, "123", "read_not_allowed"),
            ({"region": "eu"}, "123", "read_not_allowed"),
            ({"_api_url": "https://other.invalid"}, "123", "read_not_allowed"),
            ({"_session_id": None}, "123", "not_authenticated"),
            ({"_key": None}, "123", "not_authenticated"),
            ({"_appliances": None}, "123", "appliance_not_listed"),
            ({}, "456", "appliance_not_listed"),
            ({"_appliances": {"123": {"type": 0xDB}}}, "123", "unsupported_appliance"),
            ({}, str(2**48), "read_not_allowed"),
            ({}, True, "read_not_allowed"),
        )
        for updates, identifier, expected in cases:
            client = self.make_client()
            for name, value in updates.items():
                setattr(client, name, value)
            client._api_request = AsyncMock()
            with self.subTest(expected=expected), self.assertRaises(transport.NewCloudError) as ctx:
                await client.get_lan_credentials(identifier)
            self.assertEqual(ctx.exception.details["status"], expected)
            self.assertEqual(client.lan_credential_request_count, 0)
            client._api_request.assert_not_awaited()

    async def test_malformed_matching_secret_or_ambiguous_list_stops_without_a_second_request(self):
        udpid = Security.udpid((123).to_bytes(6, "little")).hex()
        valid = {"udpId": udpid, "token": "a7" * 64, "key": "d3" * 32}
        invalid = []
        for token in (None, "", "abc", "not-secret-hex", "a7 " * 64, "a7" * 1025, b"a7"):
            invalid.append({"tokenlist": [dict(valid, token=token)]})
        for key in (None, "", "d3" * 16, "d3" * 24, "d3" * 31, "d3" * 33, "private-secret"):
            invalid.append({"tokenlist": [dict(valid, key=key)]})
        invalid.extend(({"tokenlist": [valid, valid]}, {"tokenlist": None},
                        {"tokenlist": ["private-secret"]}, {}))
        for payload in invalid:
            client = self.make_client()
            client._api_request = AsyncMock(return_value=payload)
            with self.assertRaises(transport.NewCloudError) as ctx:
                await client.get_lan_credentials("123")
            self.assertIn(ctx.exception.details["status"], ("invalid_reply", "invalid_api_result"))
            self.assertNotIn("private", str(ctx.exception))
            self.assertNotIn(udpid, repr(ctx.exception.details))
            self.assertNotIn(valid["token"], repr(ctx.exception.details))
            client._api_request.assert_awaited_once()
            self.assertEqual(client.lan_credential_request_count, 1)

    async def test_auth_limit_network_and_api_failures_stop_without_retry_or_fallback(self):
        failures = [FakeResponse({"errorCode": code, "msg": "private-secret", "result": {}})
                    for code in (3106, 3144, 3201, 3301, 3004)]
        failures += [FakeResponse(b"private-secret", status=status) for status in (401, 403, 429)]
        failures += [TimeoutError("private-secret"), OSError("private-secret")]
        for failure in failures:
            client = self.make_client()
            client._session = FakeSession([failure])
            with self.assertRaises(transport.NewCloudError) as ctx:
                await client.get_lan_credentials("123")
            self.assertEqual(client.api_request_count, 1)
            self.assertEqual(client.lan_credential_request_count, 1)
            self.assertEqual(len(client._session.calls), 1)
            self.assertNotIn("private-secret", repr(ctx.exception.details))
            with self.assertRaises(transport.NewCloudError):
                await client.get_lan_credentials("123")
            self.assertEqual(len(client._session.calls), 1)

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

    async def test_relay_profiles_change_only_one_outer_option_and_remain_read_only(self):
        for variant, group, full, wait in (
            ("state_full_relay", False, "true", None),
            ("group1_full_relay", True, "true", None),
            ("state_wait_relay", False, "false", "true"),
            ("group1_wait_relay", True, "false", "true"),
        ):
            with self.subTest(variant=variant):
                client = self.make_client()
                reply = group_frame() if group else state_frame()
                client._api_request = AsyncMock(return_value=encrypted_reply(envelope(reply)))
                original = ac.GetGroupDataCommand(1) if group else ac.GetStateCommand()
                command = transport.RelayReadCommand(variant)
                await client.send_read("123", original)
                result = await client.send_read("123", command)
                self.assertIs(type(result), ac.Group1Response if group else ac.StateResponse)
                before, after = [call.args[1] for call in client._api_request.await_args_list]
                self.assertEqual(after["isFull"], full)
                self.assertEqual(after.get("waitResp"), wait)
                for key in ("applianceId", "funId", "timestamp"):
                    self.assertEqual(before[key], after[key])
                frames = [transport._unwrap_m0(transport._parse_signed_csv(
                    transport._decrypt_text(data["order"], KEY, IV))) for data in (before, after)]
                self.assertEqual(frames[0][:11], frames[1][:11])
                # Message counter/CRC may vary; both frames use the same read family.
                self.assertEqual(frames[0][10:14], frames[1][10:14])
                self.assertEqual(len(frames[0]), len(frames[1]))
                with self.assertRaises(transport.NewCloudError):
                    transport.read_command_frame(command)
                object.__setattr__(command, "variant", "unapproved")
                with self.assertRaises(transport.NewCloudError):
                    await client.send_read("123", command)
                self.assertEqual(client._api_request.await_count, 2)

    async def test_group_one_uses_real_decoder(self):
        client = self.make_client()
        client._api_request = AsyncMock(return_value=encrypted_reply(envelope(group_frame())))
        response = await client.send_read("123", ac.GetGroupDataCommand(1))
        self.assertIsInstance(response, ac.Group1Response)
        self.assertEqual(response.compressor_frequency, 42)
        self.assertEqual(response.discharge_pipe_temperature, 75)
        client._api_request.assert_awaited_once()

    async def test_known_reads_rebuild_frames_and_ignore_custom_encoders(self):
        examples = {
            "state_lua": (state_frame(), ac.StateResponse),
            "group1_compact": (group_frame(), ac.Group1Response),
            "group4_lua": (group4_frame(), ac.Group4Response),
            "group4_compact": (group4_frame(), ac.Group4Response),
            "appliance_info": (appliance_info_frame(), transport.ApplianceInfoResponse),
            "capabilities_lua_first": (capabilities_frame(), transport.CapabilitiesDeclarationResponse),
            "capabilities_lua_second": (capabilities_frame(), transport.CapabilitiesDeclarationResponse),
            "state_uart": (state_frame(), ac.StateResponse),
            "group1_homekit": (group_frame(), ac.Group1Response),
            "group4_uart": (group4_frame(), ac.Group4Response),
            "group4_iobroker": (group4_frame(), ac.Group4Response),
            "group4_nodered": (group4_frame(), ac.Group4Response),
            "capabilities_nodered": (capabilities_frame(), transport.CapabilitiesDeclarationResponse),
            "group0_compact": (group0_frame(), transport.DiagnosticReadResponse),
            "group3_compact": (group3_frame(), transport.DiagnosticReadResponse),
            "humidity_b1": (property_frame(), transport.DiagnosticReadResponse),
            "louver_vertical_b1": (property_frame(9), transport.DiagnosticReadResponse),
        }
        for variant, (reply, response_type) in examples.items():
            client = self.make_client()
            client._api_request = AsyncMock(return_value=encrypted_reply(envelope(reply)))
            command = transport.KnownReadCommand(variant)
            with (self.subTest(variant=variant),
                  patch.object(transport.secrets, "randbelow", return_value=0),
                  patch.object(transport.KnownReadCommand, "tobytes",
                               side_effect=AssertionError("caller encoder used"))):
                response = await client.send_read("123", command)
            self.assertIs(type(response), response_type)
            data = client._api_request.await_args.args[1]
            outgoing = transport._unwrap_m0(transport._parse_signed_csv(
                transport._decrypt_text(data["order"], KEY, IV)))
            self.assertEqual(outgoing.hex(), KNOWN_QUERY_FIXTURES[variant])
            self.assertEqual(transport.response_metadata(response)["frame_length"], len(reply))
            if response_type is ac.Group4Response:
                # The transport exposes only raw bytes/integers, with no
                # source-specific BCD/binary choice or fabricated W/kWh.
                raw_values = transport.raw_group4_measurements(response)
                self.assertEqual(raw_values["power_bytes_be"], [1, 0x23, 0x45])
                self.assertEqual(raw_values["power_raw_be24"], 74565)
                self.assertNotIn("power_w", raw_values)
            elif response_type is ac.Group1Response:
                self.assertEqual(response.compressor_frequency, 42)
            elif response_type is transport.CapabilitiesDeclarationResponse:
                declarations = transport.capability_declarations(response)
                self.assertEqual(declarations["raw_enums"]["0x0216"], 4)
                self.assertTrue(declarations["declared_support"]["energy_stats"])
            elif response_type is transport.DiagnosticReadResponse:
                result = transport.diagnostic_read_values(response)
                self.assertEqual(result["observation"], "received")
                self.assertTrue(result["values"])
                self.assertFalse(result["units_verified"])
            client._api_request.assert_awaited_once()

    async def test_diagnostic_reads_use_real_decoder_and_preserve_missing_or_device_status(self):
        cases = (
            ("humidity_b1", property_frame(value=b"\x00"), "missing", {}),
            ("humidity_b1", property_frame(value=b"\xff"), "missing", {}),
            ("humidity_b1", property_frame(value=b"\x65"), "invalid_value", {"indoor_humidity_raw": 101}),
            ("humidity_b1", property_frame(status=0x10), "device_status", {}),
            ("louver_vertical_b1", property_frame(9, b""), "missing", {}),
            ("louver_vertical_b1", frame(b"\xb1\x00\x00"), "missing", {}),
            ("louver_vertical_b1", property_frame(9, b"\x2c", 1), "device_status", {}),
        )
        for variant, reply, observation, values in cases:
            client = self.make_client()
            client._api_request = AsyncMock(return_value=encrypted_reply(envelope(reply)))
            with self.subTest(variant=variant, observation=observation):
                response = await client.send_read("123", transport.KnownReadCommand(variant))
                self.assertIs(type(response), transport.DiagnosticReadResponse)
                result = transport.diagnostic_read_values(response)
                self.assertEqual(result["observation"], observation)
                self.assertEqual(result["values"], values)
                self.assertEqual(response.id, 0xB1)
                self.assertEqual(response.payload, reply[10:-2])
                client._api_request.assert_awaited_once()

    async def test_diagnostic_reads_reject_wrong_families_groups_tags_and_invalid_integrity(self):
        cases = {
            "group0_compact": (group0_frame(), group3_frame(), group_frame(), property_frame()),
            "group3_compact": (group3_frame(), group0_frame(), group4_frame(), property_frame()),
            "humidity_b1": (property_frame(), property_frame(9), group0_frame(), group3_frame()),
            "louver_vertical_b1": (property_frame(9), property_frame(), group_frame(), group4_frame()),
        }
        for variant, (valid, *wrong_replies) in cases.items():
            wrong_crc = bytearray(valid)
            checksum = (-sum(valid[10:-2])) & 255
            wrong_crc[-2] = next(byte for byte in range(256)
                                 if byte not in (valid[-2], checksum))
            wrong_crc[-1] = (-sum(wrong_crc[1:-1])) & 255
            wrong_type = bytearray(valid)
            wrong_type[9] = 2
            wrong_type[-1] = (-sum(wrong_type[1:-1])) & 255
            wrong_replies.extend((state_frame(), capabilities_frame(), appliance_info_frame(),
                                  bytes(wrong_crc), bytes(wrong_type)))
            for reply in wrong_replies:
                client = self.make_client()
                client._api_request = AsyncMock(return_value=encrypted_reply(envelope(reply)))
                with self.subTest(variant=variant, family=reply[10], message_type=reply[9]):
                    with self.assertRaises(transport.NewCloudError) as ctx:
                        await client.send_read("123", transport.KnownReadCommand(variant))
                    self.assertIn(ctx.exception.details["status"], ("invalid_frame", "decode_error"))
                    self.assertEqual(transport.response_metadata(ctx.exception), {})
                    client._api_request.assert_awaited_once()

    async def test_source_comparisons_reject_unrelated_families_groups_and_bad_crc(self):
        replies = (state_frame(), group_frame(), group4_frame(), capabilities_frame(),
                   appliance_info_frame())
        expected = {
            "state_uart": 0,
            "group1_homekit": 1,
            "group4_uart": 2,
            "group4_iobroker": 2,
            "group4_nodered": 2,
            "capabilities_nodered": 3,
        }
        for variant, good_index in expected.items():
            bad_crc = bytearray(replies[good_index])
            bad_crc[-2] ^= 0x80
            bad_crc[-1] = (-sum(bad_crc[1:-1])) & 255
            bad_type = bytearray(replies[good_index])
            bad_type[9] = 2
            bad_type[-1] = (-sum(bad_type[1:-1])) & 255
            invalid_replies = [reply for index, reply in enumerate(replies)
                               if index != good_index]
            invalid_replies.extend((bytes(bad_crc), bytes(bad_type)))
            for reply in invalid_replies:
                client = self.make_client()
                client._api_request = AsyncMock(return_value=encrypted_reply(envelope(reply)))
                with self.subTest(variant=variant, reply_id=reply[10], msg_type=reply[9]):
                    with self.assertRaises(transport.NewCloudError) as ctx:
                        await client.send_read("123", transport.KnownReadCommand(variant))
                    self.assertIn(ctx.exception.details["status"], ("invalid_frame", "decode_error"))
                    self.assertEqual(transport.response_metadata(ctx.exception), {})
                    client._api_request.assert_awaited_once()

    async def test_errors_and_later_reads_do_not_reuse_prior_metadata_or_declarations(self):
        client = self.make_client()
        error = transport.NewCloudError("cloud_error", stage="request", cloud_error_code=3176)
        client._api_request = AsyncMock(side_effect=[
            encrypted_reply(envelope(appliance_info_frame(8))),
            error,
            encrypted_reply(envelope(capabilities_frame(4, protocol_version=3))),
            encrypted_reply(envelope(frame(b"\xb5\x00", protocol_version=0))),
        ])
        first = await client.send_read("123", transport.KnownReadCommand("appliance_info"))
        self.assertEqual(transport.response_metadata(first)["protocol_version"], 8)
        with self.assertRaises(transport.NewCloudError) as ctx:
            await client.send_read("123", transport.KnownReadCommand("capabilities_lua_first"))
        self.assertEqual(transport.response_metadata(ctx.exception), {})
        self.assertEqual(ctx.exception.details,
                         {"status": "cloud_error", "stage": "request", "cloud_error_code": 3176})
        third = await client.send_read("123", transport.KnownReadCommand("capabilities_lua_first"))
        fourth = await client.send_read("123", transport.KnownReadCommand("capabilities_lua_second"))
        self.assertEqual(transport.response_metadata(third)["protocol_version"], 3)
        self.assertEqual(transport.response_metadata(fourth)["protocol_version"], 0)
        self.assertEqual(transport.capability_declarations(third)["raw_enums"]["0x0216"], 4)
        self.assertEqual(transport.capability_declarations(fourth)["raw_enums"], {})
        self.assertEqual(transport.capability_declarations(fourth)["declared_support"], {})
        self.assertNotIn("_cloud_read_metadata", vars(client))
        self.assertEqual(client._api_request.await_count, 4)  # No retry after 3176.

    async def test_appliance_info_rejects_unsolicited_other_response_families(self):
        client = self.make_client()
        for reply in (state_frame(), capabilities_frame(), group_frame()):
            client._api_request = AsyncMock(return_value=encrypted_reply(envelope(reply)))
            with self.subTest(reply_id=reply[10]), self.assertRaises(transport.NewCloudError) as ctx:
                await client.send_read("123", transport.KnownReadCommand("appliance_info"))
            self.assertEqual(transport.response_metadata(ctx.exception), {})
            client._api_request.assert_awaited_once()

    async def test_mutated_selectors_subclasses_and_wire_frames_are_rejected(self):
        client = self.make_client()
        client._api_request = AsyncMock()
        class FakeKnown(transport.KnownReadCommand):
            pass
        rejected = [FakeKnown("state_lua"), ac.GetGroupDataCommand(4)]
        for invalid in (None, True, [], b"group4_lua", "display", "b0", "b1"):
            command = transport.KnownReadCommand("state_lua")
            object.__setattr__(command, "variant", invalid)
            rejected.append(command)
        # Even a valid serialized query is not an allowed command argument.
        # Single-byte mutations cannot sneak in as caller-supplied wire data.
        for encoded in KNOWN_QUERY_FIXTURES.values():
            raw = bytes.fromhex(encoded)
            rejected.append(raw)
            for index in range(len(raw)):
                changed = bytearray(raw)
                changed[index] ^= 1
                rejected.append(bytes(changed))
        for command in rejected:
            with self.subTest(command_type=type(command).__name__), self.assertRaises(transport.NewCloudError) as ctx:
                await client.send_read("123", command)
            self.assertEqual(ctx.exception.details,
                             {"status": "read_not_allowed", "stage": "read_guard"})
        client._api_request.assert_not_awaited()

    async def test_known_reads_preserve_account_membership_and_authentication_gate(self):
        for variant in KNOWN_QUERY_FIXTURES:
            command = transport.KnownReadCommand(variant)
            for setup, appliance_id, expected in (
                    ("normal", "999", "appliance_not_listed"),
                    ("wrong_type", "123", "unsupported_appliance"),
                    ("unauthenticated", "123", "not_authenticated")):
                client = self.make_client()
                client._api_request = AsyncMock()
                if setup == "wrong_type":
                    client._appliances["123"]["type"] = 0xCC
                elif setup == "unauthenticated":
                    client._session_id = None
                with self.subTest(variant=variant, setup=setup), self.assertRaises(transport.NewCloudError) as ctx:
                    await client.send_read(appliance_id, command)
                self.assertEqual(ctx.exception.details["status"], expected)
                client._api_request.assert_not_awaited()

    async def test_known_reads_do_not_retry_an_ambiguous_cloud_error(self):
        client = self.make_client()
        client._api_request = AsyncMock(side_effect=transport.NewCloudError(
            "cloud_error", stage="request", cloud_error_code=3176))
        with self.assertRaises(transport.NewCloudError):
            await client.send_read("123", transport.KnownReadCommand("group1_compact"))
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



class App2baseProfileTests(unittest.IsolatedAsyncioTestCase):
    async def test_sdk_fields_and_unchanged_default_profile(self):
        client = transport.NewCloudClient("test@example.invalid", "synthetic-only")
        client._session_id = "synthetic"
        client._session = FakeSession([
            FakeResponse({"errorCode": 0, "result": {}}),
            FakeResponse({"errorCode": 0, "result": {}}),
        ])
        endpoint = "/v1/app2base/data/transmit/new"
        extra = {"proType": '{"serviceUrl":"/orac-check/gcheck/gid/list"}',
                 "data": "synthetic"}
        await client._api_request(endpoint, extra, stage="request", sdk_app2base=True)
        await client._api_request(endpoint, extra, stage="request")
        a, b = [call[1]["data"] for call in client._session.calls]
        self.assertEqual(set(a), {"src", "sessionId", "format", "stamp", "language",
                                  "proType", "data", "sign"})
        self.assertEqual(set(b) - set(a), {"appId", "clientType", "deviceId"})
        for form in (a, b):
            unsigned = {k: v for k, v in form.items() if k != "sign"}
            self.assertEqual(form["sign"], transport._sign(endpoint, unsigned, client._app_key))

    async def test_sdk_profile_refuses_other_operations(self):
        client = transport.NewCloudClient("test@example.invalid", "synthetic-only")
        client._session_id = "synthetic"
        client._session = FakeSession([])
        good = {"proType": '{"serviceUrl":"/orac-check/gcheck/gid/list"}',
                "data": "synthetic"}
        for endpoint, extra in (
            ("/v1/user/login/new", good),
            ("/v1/app2base/data/transmit/new", {**good, "appId": "1017"}),
            ("/v1/app2base/data/transmit/new", {"proType": "other", "data": "synthetic"}),
        ):
            with self.assertRaises(transport.NewCloudError):
                await client._api_request(endpoint, extra, stage="request", sdk_app2base=True)
        self.assertEqual(client._session.calls, [])

if __name__ == "__main__":
    unittest.main()
