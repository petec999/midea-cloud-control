"""Experimental, read-only Midea /new cloud transport for a focused probe.

Protocol reference: https://github.com/veghadam/midea-cloud-cli/blob/
4fbb015b9c2fa9445e8f0448aa242f51a02621b3/midea_cloud.py
Only the cloud framing/crypto is adapted; measurements use msmart-ng decoding,
while metadata and capability declarations use narrow parsers. Device reads
are restricted to the existing msmart queries and seventeen fixed query layouts.
No device-control API is implemented. No request is automatically retried.

The protocol reference is distributed under the following license:

MIT License
Copyright (c) 2025 Adam Vegh

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import datetime as dt
import hashlib
import json
import math
import re
import secrets
from types import MappingProxyType
from urllib.parse import unquote_plus, urlencode

import aiohttp
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad
from msmart.device.AC import command as ac

# Public app identifiers from the reference, not user credentials.
CLOUDS = {
    "NetHome Plus": ("1017", "3742e9e5842d4ad59c2db887e12449f9"),
    "Midea Air": ("1117", "ff0cf6f5f0c3471de36341cab3f7a9af"),
}
REGIONS = {
    "global": "https://mapp.appsmb.com",
    "eu": "https://mapp-eu.appsmb.com",
    "us": "https://mapp-us.appsmb.com",
    "default": "https://mapp.appsmb.com",  # Reference CLI's global alias.
}
SAFE_STATUSES = frozenset({
    "timeout", "network_error", "http_error", "cloud_error",
    "response_too_large", "invalid_json", "invalid_api_result",
    "empty_api_result", "missing_login_id", "missing_session",
    "not_authenticated", "invalid_appliance_list", "appliance_not_listed",
    "unsupported_appliance", "read_not_allowed", "missing_reply",
    "invalid_reply", "decode_error", "invalid_envelope",
    "unsupported_envelope", "invalid_frame",
})
SAFE_STAGES = frozenset({
    "login_id", "login", "session_keys", "appliances", "request",
    "reply", "envelope", "protocol", "read_guard",
})
_MAX_RESPONSE_BYTES = 1024 * 1024
_MAX_ENVELOPE_BYTES = 4096
# Diagnostic budget, not a claim that LAN tokens have one fixed wire length.
# It is also below the 16-bit handshake budget after its packet identifier.
MAX_LAN_TOKEN_BYTES = 1024

# Independent query-layout implementation, not a copy of the vendor Lua.
# Padded layouts: tools/probe-all.py --vendor-frames at repository commit
# 2c3c3278d4d43f9086d3c16c9866fc18682a3ef5. The reviewed private vendor archive
# is identified only by SHA-256 (source and device identifiers are not shipped):
# 743166dc471f1119a51293a2797bd135b84f8ee77590d812e68a81ef8f5f998d.
# Compact layouts: midea-lan/midea-local, commit
# 3a44bc5c6a67e26d64690ffed3fb421830eaf336, devices/ac/message.py,
# MessageGroupDataQuery; independently matched by wuwentao/midea-lan commit
# 3d968ab1351e13b3efe5974baf5b30799ad4ea06 and TestGroupOneQuery.
# Appliance-info read: midea-local at the same pinned revision,
# midealocal/message.py, MessageQueryAppliance. It has only the outer checksum.
# B5 layouts: the reviewed private archive's all_first_frame/all_second_frame.
# Their explicit PV=3 belongs to those two queries, not to the C1 variants.
# UART queries: https://github.com/dudanov/MideaUART at
# eeea6c3e9b4474f067054592b435be1c4e466815,
# include/Appliance/AirConditioner/StatusData.h and src/Frame/Frame.cpp.
# Keep its whole inner AA frame: header[3] = header[1] ^ header[2], initial
# PV=0, state byte 20=03, power byte 21=04, then message ID and body CRC.
# HomeKit group query: https://github.com/citi94/midea-homekit-dongle at
# 911e20f423d955fedfa0cd99a5bd89ac9f5415e1, src/main.cpp GroupDataQuery.
# Its 20 pre-CRC bytes have no message ID; its MideaUART header has the XOR.
# ioBroker: https://github.com/TA2k/ioBroker.midea at
# 465d738e489d1128d8ecfe327ea5461259784f04, lib/midea/devices/ac.js
# refreshPowerUsage. The compact prefix is followed by a sequence byte.
# We use the existing bounded random query-ID policy in that field instead
# of importing the source's persistent poller/counter or unsupported cache.
# Node-RED: https://github.com/reneklootwijk/node-mideahvac at
# c6c8f800bd78a19e7834b469d7d2443d5a9d4a9a, lib/ac.js, lib/ac_common.js
# and test/01_cmds.spec.js. Both source fixtures explicitly have PV=3,
# header[3]=0 and no extra message ID; B5's third byte is fixed 0x11.
# Compact groups 0/3 and single-property B1 layout: midea-local at
# 3a44bc5c6a67e26d64690ffed3fb421830eaf336, devices/ac/message.py,
# MessageGroupDataQuery, MessageNewProtocolQuery and NewProtocolTags.
# Group 3 hardware evidence and its raw-speed interpretation are documented in
# https://github.com/midea-lan/midea-local/pull/736 (merged as
# d8027fc3c8c37d64cc0cd2ae1d227a56874f1d12). The source uses raw * 8 RPM,
# while the engineer display labels the matching raw value as set speed.
# B1 tags 0015 (indoor humidity) and 0009 (vertical louver) are individual
# read properties, never a property scan or a B0 write. The public B1 capture
# https://github.com/wuwentao/midea_ac_lan/issues/102 independently confirms
# LE tag, status, length, value, one trailing message ID and Dallas CRC8.
# Tuple entries: prefix, body length, PV, message type, body CRC, source
# shape, message-ID offset (None if absent), UART header XOR.
_KNOWN_READ_LAYOUTS = MappingProxyType({
    "state_lua": (bytes.fromhex("418100ff"), 22, 0, 3, True, "lua_body_22", 20, False),
    "group1_compact": (bytes.fromhex("412101410001"), 7, 0, 3, True, "compact_body_7", None, False),
    "group4_lua": (bytes.fromhex("41210144"), 22, 0, 3, True, "lua_body_22", 20, False),
    "group4_compact": (bytes.fromhex("412101440001"), 7, 0, 3, True, "compact_body_7", None, False),
    "appliance_info": (b"", 19, 0, 0xA0, False, "appliance_info_body_19", None, False),
    "capabilities_lua_first": (bytes.fromhex("b50100"), 4, 3, 3, True, "lua_b5_first", None, False),
    "capabilities_lua_second": (bytes.fromhex("b5010101"), 5, 3, 3, True, "lua_b5_second", None, False),
    "state_uart": (bytes.fromhex("418100ff03ff0002") + bytes(12) + b"\x03",
                   23, 0, 3, True, "uart_state_body_23", 21, True),
    "group1_homekit": (bytes.fromhex("41210141"),
                       21, 0, 3, True, "homekit_group1_body_21", None, True),
    "group4_uart": (bytes.fromhex("41210144") + bytes(17) + b"\x04",
                    24, 0, 3, True, "uart_group4_body_24", 22, True),
    "group4_iobroker": (bytes.fromhex("412101440001"),
                        8, 0, 3, True, "iobroker_group4_body_8", 6, False),
    "group4_nodered": (bytes.fromhex("412101440001"),
                       7, 3, 3, True, "nodered_group4_body_7", None, False),
    "capabilities_nodered": (bytes.fromhex("b50111"),
                            4, 3, 3, True, "nodered_b5_first", None, False),
    "group0_compact": (bytes.fromhex("412101400001"),
                       7, 0, 3, True, "compact_body_7", None, False),
    "group3_compact": (bytes.fromhex("412101430001"),
                       7, 0, 3, True, "compact_body_7", None, False),
    "humidity_b1": (bytes.fromhex("b1011500"),
                    6, 0, 3, True, "b1_single_property_body_6", 4, False),
    "louver_vertical_b1": (bytes.fromhex("b1010900"),
                           6, 0, 3, True, "b1_single_property_body_6", 4, False),
})

# Match the response family/group to the named request before invoking a
# decoder. An unsolicited C0 must not count as a successful service/power
# read. A0 is checked separately because it has no AC payload CRC.
_KNOWN_READ_RESPONSES = MappingProxyType({
    "state_lua": (0xC0, None),
    "group1_compact": (0xC1, 1),
    "group4_lua": (0xC1, 4),
    "group4_compact": (0xC1, 4),
    "capabilities_lua_first": (0xB5, None),
    "capabilities_lua_second": (0xB5, None),
    "state_uart": (0xC0, None),
    "group1_homekit": (0xC1, 1),
    "group4_uart": (0xC1, 4),
    "group4_iobroker": (0xC1, 4),
    "group4_nodered": (0xC1, 4),
    "capabilities_nodered": (0xB5, None),
    "group0_compact": (0xC1, 0),
    "group3_compact": (0xC1, 3),
    "humidity_b1": (0xB1, None),
    "louver_vertical_b1": (0xB1, None),
})

_B1_READ_TAGS = MappingProxyType({"humidity_b1": 0x0015, "louver_vertical_b1": 0x0009})
_DIAGNOSTIC_READ_VARIANTS = frozenset({"group0_compact", "group3_compact", *_B1_READ_TAGS})

# Only one-byte capability enums explicitly decoded by the pinned AC sources.
# Unknown IDs are structurally checked, then discarded without logging.
# Unknown values of known enums remain raw, without an inferred support flag.
_CAPABILITY_ENUM_IDS = frozenset({
    0x0210, 0x0212, 0x0213, 0x0214, 0x0215, 0x0216, 0x0217,
    0x0219, 0x021A, 0x021E, 0x021F, 0x0222, 0x0224,
})


class NewCloudError(Exception):
    """Only fixed categories and numeric codes are safe for probe reports."""

    def __init__(self, status, *, stage, cloud_error_code=None, http_status=None):
        if status not in SAFE_STATUSES or stage not in SAFE_STAGES:
            raise ValueError("Invalid diagnostic error category")
        super().__init__(status)
        self.details = {"status": status, "stage": stage}
        for key, value in (("cloud_error_code", cloud_error_code),
                           ("http_status", http_status)):
            if type(value) is int and abs(value) <= 1_000_000_000:
                self.details[key] = value


@dataclass(frozen=True, slots=True)
class KnownReadCommand:
    """Select one fixed read layout; never carry caller-supplied frame bytes."""

    variant: str

    def __post_init__(self):
        if type(self.variant) is not str or self.variant not in _KNOWN_READ_LAYOUTS:
            raise ValueError("Unsupported read variant")

    @property
    def source_shape(self):
        return _KNOWN_READ_LAYOUTS[self.variant][5]

    @property
    def request_length(self):
        return 11 + _KNOWN_READ_LAYOUTS[self.variant][1]

    def tobytes(self):
        """For offline inspection only; send_read rebuilds the frame itself."""
        return _known_read_frame(self.variant)


_RELAY_READ_PROFILES = MappingProxyType({
    "state_full_relay": ("state", "full"),
    "group1_full_relay": ("group1", "full"),
    "state_wait_relay": ("state", "wait"),
    "group1_wait_relay": ("group1", "wait"),
})


def _relay_read_profile(variant):
    if type(variant) is not str or variant not in _RELAY_READ_PROFILES:
        raise NewCloudError("read_not_allowed", stage="read_guard")
    return _RELAY_READ_PROFILES[variant]


@dataclass(frozen=True, slots=True)
class RelayReadCommand:
    """Cloud-only differential experiment, never a caller-provided frame or flag."""

    variant: str

    def __post_init__(self):
        _relay_read_profile(self.variant)

    @property
    def source_shape(self):
        query, profile = _relay_read_profile(self.variant)
        return "msmart_ng_" + query + "_relay_" + profile

    @property
    def request_length(self):
        query, _ = _relay_read_profile(self.variant)
        return len(read_command_frame(
            ac.GetStateCommand() if query == "state" else ac.GetGroupDataCommand(1)))


@dataclass(frozen=True, slots=True, repr=False)
class LanCredentials:
    """Private in-memory LAN credentials, bound to one selected appliance."""

    appliance_id: str
    endian: str
    token: bytes
    key: bytes

    def __post_init__(self):
        try:
            valid = (
                type(self.appliance_id) is str
                and _appliance_id(self.appliance_id) == self.appliance_id
                and int(self.appliance_id) < 2**48
                and type(self.endian) is str and self.endian in ("little", "big")
                and type(self.token) is bytes and 0 < len(self.token) <= MAX_LAN_TOKEN_BYTES
                and type(self.key) is bytes and len(self.key) == 32
            )
        except (TypeError, ValueError):
            valid = False
        if not valid:
            raise ValueError("Invalid LAN credential record")

    def __repr__(self):
        return "LanCredentials(<redacted>)"


def _query_crc8(data):
    """Dallas/Maxim CRC-8 used by the reviewed read-query layouts."""
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8C if crc & 1 else 0)
    return crc


def _known_read_frame(variant):
    # Validate again at the transport boundary, including objects modified with
    # object.__setattr__. No caller byte strings, properties or encoders are used.
    if type(variant) is not str or variant not in _KNOWN_READ_LAYOUTS:
        raise NewCloudError("read_not_allowed", stage="read_guard")
    (prefix, body_length, pv, message_type, body_crc, _,
     id_offset, header_xor) = _KNOWN_READ_LAYOUTS[variant]
    body = bytearray(body_length)
    body[:len(prefix)] = prefix
    if id_offset is not None:
        body[id_offset] = 1 + secrets.randbelow(254)
    if body_crc:
        body[-1] = _query_crc8(body[:-1])
    packet = bytearray([0xAA, 10 + body_length, 0xAC, 0, 0, 0, 0, 0, pv, message_type])
    if header_xor:
        packet[3] = packet[1] ^ packet[2]
    packet.extend(body)
    packet.append((-sum(packet[1:])) & 0xFF)
    return bytes(packet)


def read_command_frame(command):
    """Rebuild the same closed read allowlist for cloud and local transports."""
    if type(command) is KnownReadCommand:
        return _known_read_frame(command.variant)
    if type(command) is ac.GetStateCommand:
        query = ac.GetStateCommand()
    elif type(command) is ac.GetGroupDataCommand and type(command._group) is int and command._group == 1:
        query = ac.GetGroupDataCommand(1)
    else:
        raise NewCloudError("read_not_allowed", stage="read_guard")
    frame = query.tobytes()
    if (type(frame) is not bytes or len(frame) < 13 or frame[0] != 0xAA
            or frame[1] + 1 != len(frame) or frame[2] != 0xAC
            or frame[8] != 0 or frame[9:11] != b"\x03\x41"):
        raise NewCloudError("read_not_allowed", stage="read_guard")
    return frame


@dataclass(frozen=True, slots=True)
class _AAResponseMetadata:
    protocol_version: int
    message_type: int
    frame_length: int


@dataclass(frozen=True, slots=True)
class ApplianceInfoResponse:
    """Validated appliance-info header; never retain its identifying body."""

    _cloud_read_metadata: _AAResponseMetadata
    payload_length: int

    @property
    def id(self):
        return None  # The A0 frame type is not an AC payload response ID.


@dataclass(frozen=True, slots=True)
class CapabilitiesDeclarationResponse:
    """Explicit B5 declarations, without raw bodies or assumed defaults."""

    _cloud_read_metadata: _AAResponseMetadata
    payload_length: int
    _capability_ids: tuple[int, ...]
    _raw_enums: tuple[tuple[int, int], ...]
    _additional_capabilities: bool | None

    @property
    def id(self):
        return 0xB5


@dataclass(frozen=True, slots=True)
class DiagnosticReadResponse:
    """One validated, named diagnostic reply with a narrow public projection."""

    _cloud_read_metadata: _AAResponseMetadata
    payload: bytes = field(repr=False)
    query_variant: str
    observation: str
    status_detail: str
    _values: tuple[tuple[str, int], ...] = field(repr=False)
    device_status_code: int | None = None

    @property
    def id(self):
        return self.payload[0]


def diagnostic_read_values(response):
    """Return whitelisted values and interpretation limits, never raw frames."""
    if type(response) is not DiagnosticReadResponse:
        raise ValueError("Expected a validated diagnostic read")
    result = {
        "observation": response.observation,
        "status_detail": response.status_detail,
        "values": dict(response._values),
        "units_verified": False,
    }
    if response.device_status_code is not None:
        result["device_status_code"] = response.device_status_code
    if response.query_variant == "group0_compact":
        result["counter_semantics_verified"] = False
    elif response.query_variant == "group3_compact":
        result["rpm_interpretation"] = "source_derived_unverified_actual_vs_target"
    return result


def _decode_diagnostic_read(payload, metadata, variant):
    """Parse only the fixed fields needed by these four named diagnostics."""
    payload = bytes(payload)

    def result(observation, detail, values=None, device_status_code=None):
        return DiagnosticReadResponse(
            metadata, payload, variant, observation, detail,
            tuple((values or {}).items()), device_status_code,
        )

    if variant in ("group0_compact", "group3_compact"):
        group = 0 if variant == "group0_compact" else 3
        minimum = 19 if group == 0 else 11
        if (len(payload) < minimum or payload[0] != 0xC1
                or payload[3] not in (group, 0x40 | group)):
            raise NewCloudError("invalid_frame", stage="protocol")
        if group == 3:
            raw = payload[10]
            return result("received", "raw_fan_speed_with_unverified_rpm_scale", {
                "outdoor_fan_speed_raw": raw,
                "outdoor_fan_speed_source_rpm": raw * 8,
            })
        # Source C1/40 layout: three day(BE16)/hour/minute/second groups.
        # These are operating-time counters, not a measured compressor run
        # time or a power/energy measurement. Missing bytes never become zero.
        values, valid = {}, True
        for prefix, offset in (("electrify", 4), ("total_operating", 9),
                               ("current_operating", 14)):
            days = int.from_bytes(payload[offset:offset + 2], "big")
            hours, minutes, seconds = payload[offset + 2:offset + 5]
            for name, value in (("days", days), ("hours", hours),
                                ("minutes", minutes), ("seconds", seconds)):
                values[f"{prefix}_{name}_raw"] = value
            valid = valid and hours < 24 and minutes < 60 and seconds < 60
        return result(
            "received" if valid else "invalid_value",
            "raw_operating_time_counters" if valid else "counter_component_out_of_range",
            values,
        )

    if variant not in _B1_READ_TAGS or len(payload) < 3 or payload[0] != 0xB1:
        raise NewCloudError("invalid_frame", stage="protocol")
    count = payload[1]
    if count == 0:
        # B1/count0 plus exactly one trailing message ID.
        if len(payload) != 3:
            raise NewCloudError("invalid_frame", stage="protocol")
        return result("missing", "requested_property_not_returned")
    if count != 1 or len(payload) < 7:
        raise NewCloudError("invalid_frame", stage="protocol")
    tag = int.from_bytes(payload[2:4], "little")
    status, size = payload[4:6]
    # Even unsuccessful properties must be structurally complete and match
    # the exact requested tag. No extra TLV, duplicate or trailer is accepted.
    if tag != _B1_READ_TAGS[variant] or len(payload) != 7 + size:
        raise NewCloudError("invalid_frame", stage="protocol")
    if status != 0:
        return result("device_status", "property_status_nonzero", device_status_code=status)
    if size == 0:
        return result("missing", "requested_property_empty")
    if size != 1:
        raise NewCloudError("invalid_frame", stage="protocol")
    raw = payload[6]
    if variant == "louver_vertical_b1":
        # The field is a device code. Do not invent physical angle degrees.
        return result("received", "raw_louver_code", {"louver_vertical_raw": raw})
    if raw in (0, 0xFF):
        return result("missing", "humidity_zero_sentinel" if raw == 0 else "humidity_ff_sentinel")
    if raw > 100:
        return result("invalid_value", "humidity_out_of_range", {"indoor_humidity_raw": raw})
    return result("received", "source_reported_humidity", {"indoor_humidity_percent": raw})


def response_metadata(response):
    """Return a fresh safe dictionary belonging to this verified response only."""
    metadata = getattr(response, "_cloud_read_metadata", None)
    if type(metadata) is not _AAResponseMetadata:
        return {}
    return {
        "protocol_version": metadata.protocol_version,
        "message_type": metadata.message_type,
        "frame_length": metadata.frame_length,
    }


def capability_declarations(response):
    """Report declarations; none of these fields are physical measurements.

    The energy enum/sets and operating-mode sets match msmart-ng 2026.11.1
    and the pinned AC sources above. Unknown enum values stay raw and do not
    become a confident assertion that a capability is unsupported.
    """
    if type(response) is not CapabilitiesDeclarationResponse:
        raise ValueError("Expected validated capability declarations")
    enums = dict(response._raw_enums)
    support = {}
    energy = enums.get(0x0216)
    if energy is not None and 0 <= energy <= 5:
        support.update({
            "energy_stats": energy in (2, 3, 4, 5),
            "energy_setting": energy in (3, 5),
            "energy_bcd": energy in (2, 3),
        })
    modes = enums.get(0x0214)
    if modes is not None and 0 <= modes <= 15:
        support.update({
            "heat_mode": modes in (1, 2, 4, 6, 7, 9, 10, 11, 12, 13),
            "cool_mode": modes in (0, 1, 3, 4, 5, 6, 7, 8, 9, 11, 13, 14, 15),
            "dry_mode": modes in (0, 1, 5, 6, 9, 11, 13, 14, 15),
            "auto_mode": modes in (0, 1, 2, 7, 8, 9, 13, 14),
        })
    return {
        "capability_ids": list(response._capability_ids),
        "raw_enums": {f"0x{tag:04x}": value for tag, value in response._raw_enums},
        "declared_support": support,
        "additional_capabilities": response._additional_capabilities,
    }


def _decode_capability_declarations(payload, metadata):
    # Validate every declared TLV before publishing any partial interpretation.
    # A bad count, duplicate tag or truncated value is not proof of support.
    if len(payload) < 2 or payload[0] != 0xB5:
        raise NewCloudError("invalid_frame", stage="protocol")
    position, seen, ids, enums = 2, set(), [], []
    for _ in range(payload[1]):
        if position + 3 > len(payload):
            raise NewCloudError("invalid_frame", stage="protocol")
        tag = int.from_bytes(payload[position:position + 2], "little")
        size = payload[position + 2]
        position += 3
        if tag in seen or position + size > len(payload):
            raise NewCloudError("invalid_frame", stage="protocol")
        seen.add(tag)
        if tag in _CAPABILITY_ENUM_IDS:
            # A present, empty/extended known enum has ambiguous semantics.
            if size != 1:
                raise NewCloudError("invalid_frame", stage="protocol")
            ids.append(tag)
            enums.append((tag, payload[position]))
        position += size
    # With CRC already removed, known forms have no trailer, message ID only,
    # or [additional-capabilities flag, message ID]. Do not guess beyond them.
    trailing = len(payload) - position
    if trailing > 2:
        raise NewCloudError("invalid_frame", stage="protocol")
    additional = bool(payload[position]) if trailing == 2 else None
    return CapabilitiesDeclarationResponse(
        metadata, len(payload), tuple(ids), tuple(enums), additional)


def raw_group4_measurements(response):
    """Return only selected group-4 bytes/integers, without inferred units."""
    if type(response) is not ac.Group4Response:
        raise ValueError("Expected a decoded group 4 response")
    payload = response.payload
    if (type(payload) is not bytes or len(payload) < 19 or payload[0] != 0xC1
            or payload[3] & 15 != 4):
        raise ValueError("Invalid group 4 payload")
    total, current, power = payload[4:8], payload[12:16], payload[16:19]
    return {
        "total_energy_bytes_be": list(total),
        "total_energy_raw_be32": int.from_bytes(total, "big"),
        "current_energy_bytes_be": list(current),
        "current_energy_raw_be32": int.from_bytes(current, "big"),
        "power_bytes_be": list(power),
        "power_raw_be24": int.from_bytes(power, "big"),
    }


def _numeric_code(value):
    if type(value) is int:
        return value if abs(value) <= 1_000_000_000 else None
    if isinstance(value, str) and len(value) <= 11:
        try:
            result = int(value)
            return result if abs(result) <= 1_000_000_000 else None
        except ValueError:
            pass
    return None


def _appliance_id(value):
    if type(value) not in (str, int):
        raise ValueError("Invalid appliance ID")
    text = str(value)
    if not text.isascii() or not text.isdecimal() or len(text) > 20:
        raise ValueError("Invalid appliance ID")
    result = int(text)
    if not 0 < result < 2**64:
        raise ValueError("Invalid appliance ID")
    return str(result)


def _safe_model_number(value):
    """Keep only an actual numeric modelNumber, without a fallback identifier."""
    if type(value) is int:
        return value if 0 <= value < 2**64 else None
    if (type(value) is str and 0 < len(value) <= 20
            and value.isascii() and value.isdecimal()):
        number = int(value)
        return number if number < 2**64 else None
    return None


def _lan_udpid(appliance_id, endian):
    """Match msmart 2026.11.1 Security.udpid for a six-byte appliance ID."""
    digest = hashlib.sha256(int(appliance_id).to_bytes(6, endian)).digest()
    return bytes(left ^ right for left, right in zip(digest[:16], digest[16:])).hex()


def _lan_secret(value, *, is_key=False):
    # msmart accepts a nonempty token; the 1024-byte cap is our diagnostic
    # limit. Its V3 handshake derives a 32-byte value and XORs it with the key,
    # which requires a 32-byte key (not merely any AES key length).
    maximum = 32 if is_key else MAX_LAN_TOKEN_BYTES
    if (type(value) is not str or not 0 < len(value) <= maximum * 2
            or len(value) % 2 or (is_key and len(value) != 64)
            or re.fullmatch(r"[0-9A-Fa-f]+", value) is None):
        raise NewCloudError("invalid_reply", stage="reply")
    return bytes.fromhex(value)


def _sign(endpoint, data, app_key):
    params = unquote_plus(urlencode(sorted(data.items())))
    return hashlib.sha256((endpoint + params + app_key).encode("utf-8")).hexdigest()


def _encrypt_text(plaintext, key, iv):
    return AES.new(key, AES.MODE_CBC, iv=iv).encrypt(
        pad(plaintext.encode("utf-8"), AES.block_size)).hex()


def _decrypt_text(ciphertext, key, iv):
    if not isinstance(ciphertext, str) or not 0 < len(ciphertext) <= 40000:
        raise ValueError("Invalid encrypted data")
    raw = bytes.fromhex(ciphertext)
    return unpad(AES.new(key, AES.MODE_CBC, iv=iv).decrypt(raw),
                 AES.block_size).decode("utf-8")


def _signed_csv(data):
    return ",".join(str(value if value < 128 else value - 256) for value in data)


def _parse_signed_csv(text):
    values = text.split(",")
    if not 0 < len(values) <= _MAX_ENVELOPE_BYTES:
        raise ValueError("Invalid relay data length")
    result = bytearray()
    for token in values:
        value = int(token.strip())
        if not -128 <= value <= 255:
            raise ValueError("Invalid relay byte")
        result.append(value & 255)
    return bytes(result)


def _wrap_m0(payload, appliance_id, message_id, *, now=None):
    """Build the unencrypted, unauthenticated inner m0 envelope used by /new."""
    now = dt.datetime.now() if now is None else now
    frame = bytearray(56 + len(payload))
    frame[0:4] = b"\x5a\x5a\x01\x00"
    frame[4:6] = len(frame).to_bytes(2, "little")
    frame[6:8] = (0x20).to_bytes(2, "little")
    frame[8:12] = message_id.to_bytes(4, "little")
    frame[12:20] = bytes((now.microsecond // 1000 & 255,
                          now.second, now.minute, now.hour,
                          now.day, now.month, now.year % 100, now.year // 100))
    frame[20:26] = int(_appliance_id(appliance_id)).to_bytes(8, "little")[:6]
    frame[40:40 + len(payload)] = payload
    return bytes(frame)


def _unwrap_m0(data):
    """Accept raw AA replies or a complete plain m0 envelope; never guess offsets."""
    if not data or len(data) > _MAX_ENVELOPE_BYTES:
        raise NewCloudError("invalid_envelope", stage="envelope")
    if data[0] == 0xAA:
        return data
    if len(data) < 56 or data[:2] != b"\x5a\x5a":
        raise NewCloudError("invalid_envelope", stage="envelope")
    if data[2:4] != b"\x01\x00":
        raise NewCloudError("unsupported_envelope", stage="envelope")
    if int.from_bytes(data[4:6], "little") != len(data):
        raise NewCloudError("invalid_envelope", stage="envelope")
    # Flags 0 mean no inner authentication or encryption. The AC frame below
    # is still validated below according to its response family's checksums.
    return data[40:-16]


def _decode_response(data, *, expected_variant=None):
    """Validate frame boundaries omitted by msmart Frame.validate, then decode."""
    if len(data) < 12 or data[0] != 0xAA:
        raise NewCloudError("invalid_frame", stage="protocol")
    length = data[1] + 1
    # Legacy relays can zero-pad an inner AA frame. Permit only that documented
    # padding; truncated frames and trailing nonzero data remain invalid.
    if length < 12 or length > len(data) or any(data[length:]):
        raise NewCloudError("invalid_frame", stage="protocol")
    data = data[:length]
    if data[2] != 0xAC or sum(data[1:]) & 255:
        raise NewCloudError("invalid_frame", stage="protocol")
    metadata = _AAResponseMetadata(data[8], data[9], len(data))
    if expected_variant == "appliance_info":
        if data[9] != 0xA0:
            raise NewCloudError("invalid_frame", stage="protocol")
        # A0 has no AC payload CRC. Its body can identify the appliance and is
        # deliberately discarded, including any apparent subtype/serial/MAC.
        return ApplianceInfoResponse(metadata, len(data) - 11)
    if data[9] == 0xA0 or len(data) < 13:
        raise NewCloudError("invalid_frame", stage="protocol")
    payload_length = len(data) - 12
    if data[10] == 0xC0 and payload_length < 17:
        raise NewCloudError("invalid_frame", stage="protocol")
    if data[10] == 0xC1 and (payload_length < 4 or
                            (data[13] & 15 == 1 and payload_length < 15) or
                            (data[13] & 15 == 4 and payload_length < 19)):
        raise NewCloudError("invalid_frame", stage="protocol")
    if expected_variant is not None:
        if type(expected_variant) is not str or expected_variant not in _KNOWN_READ_RESPONSES:
            raise NewCloudError("invalid_frame", stage="protocol")
        family, group = _KNOWN_READ_RESPONSES[expected_variant]
        if (data[9] != 3 or data[10] != family
                or (group is not None and (payload_length < 4 or data[13] & 15 != group))):
            raise NewCloudError("invalid_frame", stage="protocol")
    if expected_variant in _DIAGNOSTIC_READ_VARIANTS:
        payload = data[10:-2]
        # msmart deliberately skips payload validation for B1; this focused
        # path requires the same CRC8/checksum alternatives as other AC reads.
        if data[-2] not in (_query_crc8(payload), (-sum(payload)) & 255):
            raise NewCloudError("decode_error", stage="protocol")
        return _decode_diagnostic_read(payload, metadata, expected_variant)
    if data[10] == 0xB5:
        if data[9] != 3:
            raise NewCloudError("invalid_frame", stage="protocol")
        # Match the existing decoder's documented CRC/checksum alternatives,
        # but never its permissive TLV handling or logging of unknown values.
        payload = data[10:-2]
        if data[-2] not in (_query_crc8(payload), (-sum(payload)) & 255):
            raise NewCloudError("decode_error", stage="protocol")
        return _decode_capability_declarations(payload, metadata)
    try:
        response = ac.Response.construct(data)
    except Exception:
        # Library exceptions can include the complete frame; never propagate.
        raise NewCloudError("decode_error", stage="protocol") from None
    # Metadata is attached only after all frame and payload validation passes.
    # It lives on this response, never on a client-wide "last response" slot.
    response._cloud_read_metadata = metadata
    return response


class NewCloudClient:
    """One fixed-region session with allowlisted status/metadata reads."""

    def __init__(self, account, password, cloud_name="NetHome Plus",
                 region="global", timeout=20):
        if cloud_name not in CLOUDS or region not in REGIONS:
            raise ValueError("Unsupported cloud or region")
        if not isinstance(account, str) or not account.strip() or not isinstance(password, str) or not password:
            raise ValueError("Missing account credentials")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 5 <= timeout <= 120:
            raise ValueError("Timeout must be between 5 and 120 seconds")
        self.region = "global" if region == "default" else region
        self._api_url = REGIONS[self.region]
        self._cloud_name = cloud_name
        self._app_id, self._app_key = CLOUDS[cloud_name]
        self._account, self._password = account, password
        self._timeout = timeout
        self._session = None
        self._session_id = None
        self._key = self._iv = None
        self._appliances = None
        self._message_id = 1
        self._api_request_count = 0
        self._lan_credential_request_count = 0
        self._lan_credential_lookup_started = False

    @property
    def api_request_count(self):
        """Number of attempted HTTP requests during this client's lifetime."""
        return self._api_request_count

    @property
    def lan_credential_request_count(self):
        """Number of getToken attempts in the current authenticated session."""
        return self._lan_credential_request_count

    async def close(self):
        if self._session is not None:
            await self._session.close()
            self._session = None
        self._session_id = None
        self._key = self._iv = None
        self._appliances = None

    async def _api_request(self, endpoint, extra, *, stage, sdk_app2base=False):
        # The authenticated d0 -> c0.a builder observed in NetHome Plus
        # uses src/sessionId/format/stamp/language, not the login profile.
        # This opt-in experiment is confined to the fixed group-list service.
        if sdk_app2base:
            if (endpoint != "/v1/app2base/data/transmit/new"
                    or stage != "request"
                    or self._cloud_name != "NetHome Plus"
                    or not self._session_id
                    or type(extra) is not dict
                    or set(extra) != {"proType", "data"}
                    or extra["proType"] != '{"serviceUrl":"/orac-check/gcheck/gid/list"}'
                    or not isinstance(extra["data"], str)
                    or not extra["data"]):
                raise NewCloudError("read_not_allowed", stage="read_guard")
        data = {
            "appId": self._app_id, "format": "2", "clientType": "1",
            "language": "en_US", "src": self._app_id,
            "stamp": dt.datetime.now().strftime("%Y%m%d%H%M%S"),
            "deviceId": hashlib.md5(self._account.encode("utf-8")).hexdigest()[:16],
        }
        if self._session_id:
            data["sessionId"] = self._session_id
        if sdk_app2base:
            for field in ("appId", "clientType", "deviceId"):
                data.pop(field)
        data.update(extra)
        data["sign"] = _sign(endpoint, data, self._app_key)
        if self._session is None:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self._timeout), trust_env=False)
        try:
            self._api_request_count += 1
            async with self._session.post(self._api_url + endpoint, data=data,
                                          allow_redirects=False) as response:
                if not 200 <= response.status < 300:
                    raise NewCloudError("http_error", stage=stage,
                                        http_status=response.status)
                raw = bytearray()
                async for chunk in response.content.iter_chunked(8192):
                    raw.extend(chunk)
                    if len(raw) > _MAX_RESPONSE_BYTES:
                        raise NewCloudError("response_too_large", stage=stage)
        except NewCloudError:
            raise
        except (TimeoutError, asyncio.TimeoutError):
            raise NewCloudError("timeout", stage=stage) from None
        except Exception:
            raise NewCloudError("network_error", stage=stage) from None
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeError):
            raise NewCloudError("invalid_json", stage=stage) from None
        if not isinstance(payload, dict):
            raise NewCloudError("invalid_api_result", stage=stage)
        code = _numeric_code(payload.get("errorCode"))
        if code is None:
            raise NewCloudError("invalid_api_result", stage=stage)
        if code != 0:
            raise NewCloudError("cloud_error", stage=stage, cloud_error_code=code)
        result = payload.get("result")
        if result is None:
            raise NewCloudError("empty_api_result", stage=stage)
        if not isinstance(result, dict):
            raise NewCloudError("invalid_api_result", stage=stage)
        return result

    async def login(self):
        self._session_id = None
        self._key = self._iv = None
        self._appliances = None
        self._lan_credential_request_count = 0
        self._lan_credential_lookup_started = False
        response = await self._api_request(
            "/v1/user/login/id/get", {"loginAccount": self._account}, stage="login_id")
        login_id = response.get("loginId")
        if not isinstance(login_id, str) or not login_id:
            raise NewCloudError("missing_login_id", stage="login_id")
        password_hash = hashlib.sha256(self._password.encode("utf-8")).hexdigest()
        encrypted_password = hashlib.sha256(
            (login_id + password_hash + self._app_key).encode("utf-8")).hexdigest()
        response = await self._api_request("/v1/user/login/new", {
            "loginAccount": self._account, "password": encrypted_password,
            "clientType": "1", "pushType": "5", "pushToken": "false",
            "encryptVersion": "1",
        }, stage="login")
        session_id = response.get("sessionId")
        if not isinstance(session_id, str) or not session_id:
            raise NewCloudError("missing_session", stage="login")
        try:
            root = hashlib.sha256(self._app_key.encode("ascii")).hexdigest()
            key, iv = root[:16].encode("ascii"), root[16:32].encode("ascii")
            session_key = _decrypt_text(response.get("accessToken"), key, iv).encode("utf-8")
            session_iv = _decrypt_text(response.get("randomData"), key, iv).encode("utf-8")
            if len(session_key) not in (16, 24, 32) or len(session_iv) != 16:
                raise ValueError("Invalid session key length")
        except Exception:
            raise NewCloudError("decode_error", stage="session_keys") from None
        self._session_id, self._key, self._iv = session_id, session_key, session_iv

    async def list_appliances(self):
        if not self._session_id:
            raise NewCloudError("not_authenticated", stage="appliances")
        self._appliances = None
        response = await self._api_request(
            "/v1/appliance/user/list/get/new", {}, stage="appliances")
        items = response.get("list")
        if not isinstance(items, list) or len(items) > 4096:
            raise NewCloudError("invalid_appliance_list", stage="appliances")
        appliances = {}
        try:
            for item in items:
                aid = _appliance_id(item["id"])
                device_type = item.get("type")
                if type(device_type) is str:
                    device_type = int(device_type, 16)
                if type(device_type) is not int or aid in appliances:
                    raise ValueError("Invalid appliance entry")
                appliances[aid] = {
                    "name": item.get("name") if isinstance(item.get("name"), str) else "Appliance",
                    "type": device_type,
                    "online": item.get("onlineStatus") in ("1", 1, True),
                    "model_number": _safe_model_number(item.get("modelNumber")),
                }
        except (KeyError, TypeError, ValueError, AttributeError):
            raise NewCloudError("invalid_appliance_list", stage="appliances") from None
        # A caller may inspect its copy, but cannot add a listed appliance by
        # modifying the returned mapping before requesting its LAN credentials.
        self._appliances = {aid: item.copy() for aid, item in appliances.items()}
        return appliances

    async def get_lan_credentials(self, appliance_id):
        """Fetch one matching private pair, using at most two known UDP IDs.

        Source: msmart 2026.11.1 BaseCloud.get_token/Discover._authenticate_device
        and midea-local 15.3.0 get_cloud_keys. Use only this NetHome Plus session;
        there are no default accounts, alternate apps/regions or retries.
        """
        if (self._cloud_name != "NetHome Plus" or self.region != "global"
                or self._api_url != REGIONS["global"]):
            raise NewCloudError("read_not_allowed", stage="read_guard")
        if not self._session_id or self._key is None or self._iv is None:
            raise NewCloudError("not_authenticated", stage="request")
        try:
            aid = _appliance_id(appliance_id)
            if int(aid) >= 2**48:
                raise ValueError
        except (TypeError, ValueError):
            raise NewCloudError("read_not_allowed", stage="read_guard") from None
        if self._appliances is None or aid not in self._appliances:
            raise NewCloudError("appliance_not_listed", stage="read_guard")
        if self._appliances[aid]["type"] != 0xAC:
            raise NewCloudError("unsupported_appliance", stage="read_guard")
        if self._lan_credential_lookup_started:
            raise NewCloudError("read_not_allowed", stage="read_guard")
        self._lan_credential_lookup_started = True
        seen_udpids = set()
        for endian in ("little", "big"):
            udpid = _lan_udpid(aid, endian)
            # Palindromic six-byte IDs have only one distinct derivation.
            if udpid in seen_udpids:
                continue
            seen_udpids.add(udpid)
            self._lan_credential_request_count += 1
            response = await self._api_request("/v1/iot/secure/getToken", {
                "udpid": udpid, "applianceCodes": aid,
            }, stage="request")
            tokens = response.get("tokenlist")
            if (not isinstance(tokens, list) or len(tokens) > 4096
                    or any(not isinstance(item, dict) for item in tokens)):
                raise NewCloudError("invalid_api_result", stage="reply")
            matches = [item for item in tokens if type(item.get("udpId")) is str
                       and item["udpId"].lower() == udpid]
            if len(matches) > 1:
                raise NewCloudError("invalid_reply", stage="reply")
            if matches:
                selected = matches[0]
                token = _lan_secret(selected.get("token"))
                key = _lan_secret(selected.get("key"), is_key=True)
                return (LanCredentials(aid, endian, token, key),)
        return ()

    async def send_read(self, appliance_id, command):
        # Rebuild allowlisted queries, so modified attributes or a monkeypatched
        # instance method cannot turn an accepted query object into a write.
        profile = None
        if type(command) is RelayReadCommand:
            query, profile = _relay_read_profile(command.variant)
            # Same default AA read as the prior experiments; only the outer
            # relay option changes. LAN read_command_frame still rejects this type.
            frame = read_command_frame(
                ac.GetStateCommand() if query == "state" else ac.GetGroupDataCommand(1))
            variant = "state_lua" if query == "state" else "group1_compact"
        else:
            frame = read_command_frame(command)
            variant = command.variant if type(command) is KnownReadCommand else None
        if not self._session_id or self._key is None or self._iv is None:
            raise NewCloudError("not_authenticated", stage="request")
        aid = _appliance_id(appliance_id)
        if self._appliances is None or aid not in self._appliances:
            raise NewCloudError("appliance_not_listed", stage="read_guard")
        if self._appliances[aid]["type"] != 0xAC:
            raise NewCloudError("unsupported_appliance", stage="read_guard")
        self._message_id = (self._message_id + 1) & 0xFFFFFFFF
        order = _encrypt_text(_signed_csv(_wrap_m0(frame, aid, self._message_id)),
                              self._key, self._iv)
        params = {
            "applianceId": aid, "order": order, "funId": "0008",
            "timestamp": "true", "isFull": "true" if profile == "full" else "false",
        }
        if profile == "wait":
            params["waitResp"] = "true"
        response = await self._api_request("/v1/appliance/transparent/send/new",
                                           params, stage="request")
        reply = response.get("reply")
        if reply is None or reply == "":
            raise NewCloudError("missing_reply", stage="reply")
        if not isinstance(reply, str):
            raise NewCloudError("invalid_reply", stage="reply")
        try:
            data = _parse_signed_csv(_decrypt_text(reply, self._key, self._iv))
        except Exception:
            raise NewCloudError("decode_error", stage="envelope") from None
        return _decode_response(_unwrap_m0(data), expected_variant=variant)
