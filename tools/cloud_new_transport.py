"""Experimental, read-only Midea /new cloud transport for a focused probe.

Protocol reference: https://github.com/veghadam/midea-cloud-cli/blob/
4fbb015b9c2fa9445e8f0448aa242f51a02621b3/midea_cloud.py
Only the cloud framing/crypto is adapted; measurements use msmart-ng decoding,
while metadata and capability declarations use narrow parsers. Device reads
are restricted to the existing msmart queries and seven fixed query layouts.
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
from dataclasses import dataclass
import datetime as dt
import hashlib
import json
import math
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
# Tuple entries: prefix, body length, PV, message type, body CRC, source shape.
_KNOWN_READ_LAYOUTS = MappingProxyType({
    "state_lua": (bytes.fromhex("418100ff"), 22, 0, 3, True, "lua_body_22"),
    "group1_compact": (bytes.fromhex("412101410001"), 7, 0, 3, True, "compact_body_7"),
    "group4_lua": (bytes.fromhex("41210144"), 22, 0, 3, True, "lua_body_22"),
    "group4_compact": (bytes.fromhex("412101440001"), 7, 0, 3, True, "compact_body_7"),
    "appliance_info": (b"", 19, 0, 0xA0, False, "appliance_info_body_19"),
    "capabilities_lua_first": (bytes.fromhex("b50100"), 4, 3, 3, True, "lua_b5_first"),
    "capabilities_lua_second": (bytes.fromhex("b5010101"), 5, 3, 3, True, "lua_b5_second"),
})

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
    prefix, body_length, pv, message_type, body_crc, _ = _KNOWN_READ_LAYOUTS[variant]
    body = bytearray(body_length)
    body[:len(prefix)] = prefix
    if body_length == 22:
        body[-2] = 1 + secrets.randbelow(254)
    if body_crc:
        body[-1] = _query_crc8(body[:-1])
    packet = bytearray([0xAA, 10 + body_length, 0xAC, 0, 0, 0, 0, 0, pv, message_type])
    packet.extend(body)
    packet.append((-sum(packet[1:])) & 0xFF)
    return bytes(packet)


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
        self._app_id, self._app_key = CLOUDS[cloud_name]
        self._account, self._password = account, password
        self._timeout = timeout
        self._session = None
        self._session_id = None
        self._key = self._iv = None
        self._appliances = None
        self._message_id = 1

    async def close(self):
        if self._session is not None:
            await self._session.close()
            self._session = None
        self._session_id = None
        self._key = self._iv = None
        self._appliances = None

    async def _api_request(self, endpoint, extra, *, stage):
        data = {
            "appId": self._app_id, "format": "2", "clientType": "1",
            "language": "en_US", "src": self._app_id,
            "stamp": dt.datetime.now().strftime("%Y%m%d%H%M%S"),
            "deviceId": hashlib.md5(self._account.encode("utf-8")).hexdigest()[:16],
        }
        if self._session_id:
            data["sessionId"] = self._session_id
        data.update(extra)
        data["sign"] = _sign(endpoint, data, self._app_key)
        if self._session is None:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self._timeout), trust_env=False)
        try:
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
                }
        except (KeyError, TypeError, ValueError, AttributeError):
            raise NewCloudError("invalid_appliance_list", stage="appliances") from None
        self._appliances = appliances
        return appliances

    async def send_read(self, appliance_id, command):
        # Rebuild allowlisted queries, so modified attributes or a monkeypatched
        # instance method cannot turn an accepted query object into a write.
        variant = None
        if type(command) is ac.GetStateCommand:
            query = ac.GetStateCommand()
        elif type(command) is ac.GetGroupDataCommand and type(command._group) is int and command._group == 1:
            query = ac.GetGroupDataCommand(1)
        elif type(command) is KnownReadCommand:
            variant = command.variant
            if type(variant) is not str or variant not in _KNOWN_READ_LAYOUTS:
                raise NewCloudError("read_not_allowed", stage="read_guard")
        else:
            raise NewCloudError("read_not_allowed", stage="read_guard")
        if not self._session_id or self._key is None or self._iv is None:
            raise NewCloudError("not_authenticated", stage="request")
        aid = _appliance_id(appliance_id)
        if self._appliances is None or aid not in self._appliances:
            raise NewCloudError("appliance_not_listed", stage="read_guard")
        if self._appliances[aid]["type"] != 0xAC:
            raise NewCloudError("unsupported_appliance", stage="read_guard")
        frame = _known_read_frame(variant) if variant is not None else query.tobytes()
        if variant is None and (frame[9] != 3 or frame[10] != 0x41):
            raise NewCloudError("read_not_allowed", stage="read_guard")
        if variant is not None:
            layout = _KNOWN_READ_LAYOUTS[variant]
            if frame[8] != layout[2] or frame[9] != layout[3]:
                raise NewCloudError("read_not_allowed", stage="read_guard")
        self._message_id = (self._message_id + 1) & 0xFFFFFFFF
        order = _encrypt_text(_signed_csv(_wrap_m0(frame, aid, self._message_id)),
                              self._key, self._iv)
        response = await self._api_request("/v1/appliance/transparent/send/new", {
            "applianceId": aid, "order": order, "funId": "0008",
            "timestamp": "true", "isFull": "false",
        }, stage="request")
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
