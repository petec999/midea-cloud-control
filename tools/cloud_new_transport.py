"""Experimental, read-only Midea /new cloud transport for a focused probe.

Protocol reference: https://github.com/veghadam/midea-cloud-cli/blob/
4fbb015b9c2fa9445e8f0448aa242f51a02621b3/midea_cloud.py
Only the cloud framing/crypto is adapted; AC queries and decoding use msmart-ng.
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
import datetime as dt
import hashlib
import json
import math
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
    # is still checked using its checksum and payload CRC by msmart-ng.
    return data[40:-16]


def _decode_response(data):
    """Validate frame boundaries omitted by msmart Frame.validate, then decode."""
    if len(data) < 13 or data[0] != 0xAA:
        raise NewCloudError("invalid_frame", stage="protocol")
    length = data[1] + 1
    # Legacy relays can zero-pad an inner AA frame. Permit only that documented
    # padding; truncated frames and trailing nonzero data remain invalid.
    if length < 13 or length > len(data) or any(data[length:]):
        raise NewCloudError("invalid_frame", stage="protocol")
    data = data[:length]
    payload_length = len(data) - 12
    if data[10] == 0xC0 and payload_length < 17:
        raise NewCloudError("invalid_frame", stage="protocol")
    if data[10] == 0xC1 and (payload_length < 4 or
                            (data[13] & 15 == 1 and payload_length < 15)):
        raise NewCloudError("invalid_frame", stage="protocol")
    try:
        return ac.Response.construct(data)
    except Exception:
        # Library exceptions can include the complete frame; never propagate.
        raise NewCloudError("decode_error", stage="protocol") from None


class NewCloudClient:
    """One fixed-region session, with only C0 and group-1 device reads exposed."""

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
        if type(command) is ac.GetStateCommand:
            query = ac.GetStateCommand()
        elif type(command) is ac.GetGroupDataCommand and type(command._group) is int and command._group == 1:
            query = ac.GetGroupDataCommand(1)
        else:
            raise NewCloudError("read_not_allowed", stage="read_guard")
        if not self._session_id or self._key is None or self._iv is None:
            raise NewCloudError("not_authenticated", stage="request")
        aid = _appliance_id(appliance_id)
        if self._appliances is None or aid not in self._appliances:
            raise NewCloudError("appliance_not_listed", stage="read_guard")
        if self._appliances[aid]["type"] != 0xAC:
            raise NewCloudError("unsupported_appliance", stage="read_guard")
        frame = query.tobytes()
        if frame[9] != 3 or frame[10] != 0x41:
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
        return _decode_response(_unwrap_m0(data))
