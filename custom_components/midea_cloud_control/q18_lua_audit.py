"""Read the vendor's model-only protocol definition; never execute Lua.

The authenticated metadata lookup is the existing Q18/0 diagnostic.
The separate CDN GET carries no account credentials, cookies or session
headers. Unknown hosts, redirects and nonpublic DNS answers fail closed.
CBC decoding uses the public NetHome application constant, not user keys.
"""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import logging
import re
from typing import Any
from urllib.parse import urlsplit

import aiohttp
from aiohttp.resolver import ThreadedResolver
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad
from midealocal.cloud import SUPPORTED_CLOUDS
from yarl import URL

from .q18_lua_metadata import ENDPOINT, lookup_fields, summarize_metadata

MODE = "q18_lua_source_audit"
LEGACY_ENDPOINT = "/v1/appliance/protocol/lua/luaGet"
MAX_CIPHERTEXT = 2_000_000
VENDOR_DOMAINS = ("appsmb.com", "smartmidea.net", "midea.com", "midea.cn")
ARCHIVE_BLOBS = {
    "a4337bb2d92cecf525c8b9310aa51d5baea3de11",
    "bbda09b703a9b65615666f7cadb0805d120e4e9c",
}
ARCHIVE_QUERY_NAMES = frozenset(["a0_query","all_first_frame","all_second_frame","anion","auto_prevent_straight_wind","auto_temp_down","auto_temp_up","body_check","buzzer","child_prevent_cold_wind","comfort_power_save","comfort_sleep","cool_hot_sense","cool_temp_down","cool_temp_up","current_work_time","cvp","dr_time","dr_time_hour","dry","eco","error_code_query","even_wind","extreme_wind","fa_no_wind_sense","face_register","filter_value","fresh_air","fresh_filter_time_total","fresh_filter_time_use","fresh_filter_timeout","fresh_filter_timeout_ae2","group_data_five","group_data_four","guide_strip_type","has_cool_heat_amount","has_icheck","heat_temp_down","heat_temp_up","high_temperature_monitor","ieco_switch","independent_ptc","indoor_humidity","indoor_temperature","intelligent_control","intelligent_wind","jet_cool","kick_quilt","main_horizontal_guide_strip_1","main_horizontal_guide_strip_2","main_horizontal_guide_strip_3","main_horizontal_guide_strip_4","mito_cool","mito_heat","mode","mode_query","natural_wind","no_wind_sense","nobody_energy_save","operating_time","outdoor_temperature","parent_control","pm25_value","power","power_off_time_value","power_off_timer","power_on_time_value","power_on_timer","power_saving","pre_cool_hot","prevent_cold","prevent_straight_wind","prevent_straight_wind_flag","prevent_straight_wind_lr","prevent_straight_wind_select","prevent_super_cool","ptc","purifier","rate_select","remote_control_lock","screen_display","screen_display_now","security","self_clean","single_tuyere","small_temperature","sound","strong_wind","sup_horizontal_guide_strip_1","sup_horizontal_guide_strip_2","sup_horizontal_guide_strip_3","sup_horizontal_guide_strip_4","temperature","tubro","twins_machine","voice_control","voice_control_new","volume_control","water_pump","water_washing","wind_around","wind_avoid","wind_speed","wind_straight","wind_swing_lr","wind_swing_lr_angle","wind_swing_lr_under","wind_swing_ud","wind_swing_ud_angle","yb_wind_avoid"])
ENGINEERING_NAMES = frozenset({
    "fr", "ft", "t2", "t3", "tp", "compressor_frequency",
    "target_compressor_frequency", "compressor_freq", "comp_run_freq",
    "compressor_speed", "compressor_target_frequency", "defrost",
    "defrosting", "indoor_coil_temperature", "outdoor_coil_temperature",
    "discharge_temperature", "indoor_fan_speed", "outdoor_fan_speed",
    "compressor_current", "compressor_voltage", "compressor_power",
    "real_time_power", "real_time_power_10", "current_humidity",
})

LONG_OPEN = re.compile(r"\[(=*)\[")
SHORT_STRING = re.compile(r"""(?:"(?:\\[\s\S]|[^"\\])*"|'(?:\\[\s\S]|[^'\\])*')""")
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
NUMBER = re.compile(r"0[xX][0-9a-fA-F]+|(?:\d+(?:\.(?!\.)\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
SPACE = re.compile(r"\s+")


def tokens(source: str) -> list[tuple[str, str]]:
    """Small static Lua lexer, not a Lua interpreter or syntax validator."""
    result = []
    pos = 0
    source = source.lstrip("\ufeff")
    while pos < len(source):
        if m := SPACE.match(source, pos):
            pos = m.end()
            continue
        comment = source.startswith("--", pos)
        start = pos + 2 if comment else pos
        long = LONG_OPEN.match(source, start)
        if long:
            close = "]" + long.group(1) + "]"
            end = source.find(close, long.end())
            if end < 0:
                raise ValueError("unterminated_lua_long_literal")
            if not comment:
                result.append(("string", source[long.end():end]))
            pos = end + len(close)
            continue
        if comment:
            end = source.find("\n", start)
            pos = len(source) if end < 0 else end + 1
            continue
        if m := SHORT_STRING.match(source, pos):
            result.append(("string", m.group()[1:-1]))
        elif m := WORD.match(source, pos):
            result.append(("word", m.group()))
        elif m := NUMBER.match(source, pos):
            result.append(("number", m.group()))
        else:
            c = source[pos]
            if c in ("'", '"'):
                raise ValueError("unterminated_lua_string")
            if source.startswith("==", pos):
                result.append(("symbol", "=="))
                pos += 2
            elif c in "+-*/%^#=<>~;:,().{}[]":
                result.append(("symbol", c))
                pos += 1
            else:
                raise ValueError("unrecognized_lua_token")
            continue
        pos = m.end()
    return result


def blob_id(data: bytes) -> str:
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()


def inspect_source(source: str) -> dict[str, Any]:
    """Summarize recognized static patterns, not runtime capability claims."""
    lexed = tokens(source)
    raw = source.encode("utf-8")
    normalized = source.replace("\r\n", "\n")
    with_header = 'local bit = require "bit"\n' + normalized
    forms = {raw, normalized.encode(), with_header.encode(),
             with_header.replace("\n", "\r\n").encode()}
    functions = {
        lexed[i+1][1] for i, t in enumerate(lexed[:-1])
        if t == ("word", "function") and lexed[i+1][0] == "word"
    }
    query_positions = [
        (i, lexed[i+2][1])
        for i in range(len(lexed)-2)
        if lexed[i:i+2] == [("word", "queryType"), ("symbol", "==")]
        and lexed[i+2][0] == "string"
    ]
    selectors = set()
    for i, _name in query_positions:
        # Recognize the literal 41 21 01 4x C1-group query construction
        # only inside this branch. No commands are built or sent.
        assignments = {}
        for j in range(i+3, min(i+220, len(lexed)-5)):
            if lexed[j] in (("word", "elseif"), ("word", "else")):
                break
            if (lexed[j] == ("word", "bodyBytes")
                and lexed[j+1] == ("symbol", "[")
                and lexed[j+2][0] == "number"
                and lexed[j+3:j+5] == [("symbol", "]"), ("symbol", "=")]
                and lexed[j+5][0] == "number"):
                try:
                    idx = int(lexed[j+2][1], 0)
                    val = int(lexed[j+5][1], 0)
                except ValueError:
                    continue
                if idx in range(4):
                    if idx in assignments and assignments[idx] != val:
                        assignments[idx] = -1
                    else:
                        assignments[idx] = val
        if tuple(assignments.get(k) for k in range(3)) == (0x41, 0x21, 1):
            tag = assignments.get(3, -1)
            if 0x40 <= tag <= 0x4f:
                selectors.add(tag & 15)
    query_names = {name for _, name in query_positions}
    keys = {
        lexed[i+2][1].lower()
        for i in range(len(lexed)-3)
        if lexed[i] in (("word", "keyP"), ("word", "streams"))
        and lexed[i+1] == ("symbol", "[") and lexed[i+2][0] == "string"
        and lexed[i+3] == ("symbol", "]")
    }
    recognized = {"jsonToData", "dataToJson", "binToModel"} <= functions
    return {
        "status": "static_source_audited" if recognized else "unrecognized_protocol_structure",
        "source_bytes": len(raw),
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "matches_public_archive_blob": any(blob_id(x) in ARCHIVE_BLOBS for x in forms),
        "recognized_legacy_structure": recognized,
        "named_query_count": len(query_names),
        "query_names_added_count": len(query_names - ARCHIVE_QUERY_NAMES),
        "query_names_missing_count": len(ARCHIVE_QUERY_NAMES - query_names),
        "literal_c1_groups": sorted(selectors),
        "additional_literal_c1_groups": sorted(selectors - {4, 5}),
        "engineering_key_candidates": sorted(keys & ENGINEERING_NAMES),
        "engineering_query_candidates": sorted({x.lower() for x in query_names} & ENGINEERING_NAMES),
        "model_binding_verified": False,
        "physical_measurements": False,
    }


def vendor_url(value: Any) -> URL | None:
    if (not isinstance(value, str) or not 1 <= len(value) <= 8192
            or not value.isascii() or any(ord(c) <= 32 or ord(c) == 127 for c in value)
            or "\\" in value):
        return None
    try:
        split = urlsplit(value)
        url = URL(value, encoded=True)
        host = split.hostname
        if (split.scheme != "https" or not host or url.host != host
                or split.username is not None or split.password is not None
                or split.fragment or split.port not in (None, 443)
                or url.port != 443 or not split.path or split.path == "/"):
            return None
        if not any(host == d or host.endswith("." + d) for d in VENDOR_DOMAINS):
            return None
        return url
    except (ValueError, TypeError, UnicodeError):
        return None


def reference_shape(response: Any) -> dict[str, Any]:
    """Describe only fixed categories; never return a full URL or filename.

    Public vendor-branded CDN hostname hints are limited to simple DNS labels,
    not opaque IDs. A hint is not an allowlist entry or ownership proof.
    """
    result = {
        "filename_shape": "missing",
        "url_scheme": "missing",
        "host_family": "unknown",
        "url_rejection": "missing_reference",
    }
    if not isinstance(response, dict):
        return result
    name = response.get("fileName")
    if name is not None:
        if not isinstance(name, str):
            result["filename_shape"] = "nonstring"
        elif not name:
            result["filename_shape"] = "empty"
        elif re.fullmatch(r"T_0000_AC_00000Q18_[0-9]{10}\.lua", name):
            result["filename_shape"] = "q18_named_revision"
        elif "00000Q18" in name.upper():
            result["filename_shape"] = "q18_other_format"
        elif name.lower().endswith(".lua"):
            result["filename_shape"] = "other_lua_name"
        else:
            result["filename_shape"] = "other_format"
    value = response.get("url")
    if not isinstance(value, str) or not value:
        return result
    if len(value) > 8192 or not value.isascii() or any(
        ord(c) <= 32 or ord(c) == 127 for c in value
    ) or "\\" in value:
        result["url_rejection"] = "invalid_characters_or_length"
        return result
    try:
        split = urlsplit(value)
        host = split.hostname
        scheme = split.scheme
        result["url_scheme"] = scheme if scheme in ("http", "https") else "relative_or_other"
        if host:
            for domain in VENDOR_DOMAINS:
                if host == domain or host.endswith("." + domain):
                    result["host_family"] = domain
                    break
            else:
                for domain, family in (
                    ("amazonaws.com", "aws"),
                    ("amazonaws.com.cn", "aws_china"),
                    ("cloudfront.net", "cloudfront"),
                    ("aliyuncs.com", "aliyun"),
                    ("myqcloud.com", "tencent"),
                    ("midea.com.cn", "midea_cn_not_allowlisted"),
                ):
                    if host == domain or host.endswith("." + domain):
                        result["host_family"] = family
                        # Only static brand-labelled hostnames; no numeric
                        # identifiers except ordinary AWS region suffixes.
                        if (re.fullmatch(r"(?:[a-z][a-z-]{0,62}\.)+(?:com|net|cn)", host)
                                and any(x in host.split(".")[0] for x in
                                        ("midea", "appsmb", "nethome"))):
                            result["vendor_branded_host_hint"] = host
                        break
                else:
                    try:
                        ipaddress.ip_address(host)
                    except ValueError:
                        result["host_family"] = "other_dns"
                    else:
                        result["host_family"] = "ip_literal"
        if not host:
            reason = "missing_host"
        elif split.username is not None or split.password is not None:
            reason = "userinfo_not_allowed"
        elif split.fragment:
            reason = "fragment_not_allowed"
        elif scheme != "https":
            reason = "non_https"
        elif split.port not in (None, 443):
            reason = "unexpected_port"
        elif not split.path or split.path == "/":
            reason = "missing_file_path"
        elif result["host_family"] not in VENDOR_DOMAINS:
            reason = "host_not_allowlisted"
        elif vendor_url(value) is None:
            reason = "parser_disagreement"
        else:
            reason = None
        result["url_rejection"] = reason
    except (ValueError, TypeError, UnicodeError):
        result["url_rejection"] = "malformed_url"
    return result


class PublicResolver(ThreadedResolver):
    """Reject private/link-local/loopback DNS answers at actual connect time."""
    async def resolve(self, host, port=0, family=0):
        answers = await super().resolve(host, port, family)
        if not answers or any(
            not ipaddress.ip_address(answer["host"]).is_global
            or ipaddress.ip_address(answer["host"]).is_multicast
            or ipaddress.ip_address(answer["host"]).is_reserved
            for answer in answers
        ):
            raise OSError("nonpublic_vendor_dns")
        return answers


async def download_definition(url: URL) -> bytes:
    """Bounded anonymous HTTPS GET; never follow redirects."""
    resolver = PublicResolver()
    try:
        connector = aiohttp.TCPConnector(resolver=resolver, use_dns_cache=False)
        async with aiohttp.ClientSession(
            connector=connector, cookie_jar=aiohttp.DummyCookieJar(),
            trust_env=False, auto_decompress=False,
            timeout=aiohttp.ClientTimeout(total=10),
            headers={"Accept-Encoding": "identity"},
        ) as session:
            async with session.get(url, allow_redirects=False) as response:
                if response.status != 200:
                    raise ValueError("definition_http_rejected")
                if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise ValueError("unexpected_content_encoding")
                if response.content_length is not None and response.content_length > MAX_CIPHERTEXT:
                    raise ValueError("definition_too_large")
                data = bytearray()
                async for chunk in response.content.iter_chunked(16384):
                    data.extend(chunk)
                    if len(data) > MAX_CIPHERTEXT:
                        raise ValueError("definition_too_large")
                return bytes(data)
    finally:
        await resolver.close()


def decode_definition(raw: bytes, *, legacy: bool = False) -> str:
    """Vendor CBC or legacy ECB format; only the public app constant is used."""
    if not raw or len(raw) > MAX_CIPHERTEXT:
        raise ValueError("invalid_ciphertext_size")
    data = raw.strip()
    if not re.fullmatch(rb"[0-9A-Fa-f]+", data) or len(data) % 32:
        raise ValueError("unexpected_ciphertext_format")
    app_key = str(SUPPORTED_CLOUDS["NetHome Plus"]["app_key"])
    if legacy:
        digest = hashlib.md5(app_key.encode("ascii"), usedforsecurity=False).hexdigest()
        cipher = AES.new(digest[:16].encode("ascii"), AES.MODE_ECB)
    else:
        digest = hashlib.sha256(app_key.encode("ascii")).hexdigest()
        cipher = AES.new(digest[:16].encode("ascii"), AES.MODE_CBC,
                         iv=digest[16:32].encode("ascii"))
    return unpad(cipher.decrypt(bytes.fromhex(data.decode("ascii"))), 16).decode("utf-8")


async def _audit_endpoint(cloud: Any, endpoint: str) -> dict[str, Any]:
    data = cloud._make_general_data()
    if not isinstance(data, dict):
        raise ValueError("unsupported_cloud_client")
    response = await asyncio.wait_for(cloud._api_request(
        endpoint=endpoint, data={**data, **lookup_fields()}, raise_for_error=True
    ), timeout=12)
    result = summarize_metadata(response)
    result["mode"] = MODE
    result["endpoint"] = "legacy" if endpoint == LEGACY_ENDPOINT else "cbc"
    result.update(reference_shape(response))
    if not isinstance(response, dict) or not result["download_reference_present"]:
        return result
    name = response.get("fileName")
    result["filename_mentions_q18"] = isinstance(name, str) and "00000Q18" in name.upper()
    url = vendor_url(response.get("url"))
    if url is None:
        result["status"] = "download_host_or_url_not_verified"
        return result
    try:
        content = await download_definition(url)
    except (aiohttp.ClientError, OSError, ValueError, TimeoutError):
        result["status"] = "definition_download_failed"
        return result
    try:
        source = decode_definition(content, legacy=(endpoint == LEGACY_ENDPOINT))
        result.update(inspect_source(source))
    except (ValueError, UnicodeError):
        result["status"] = "definition_decode_or_static_parse_failed"
    return result


async def audit_definition(cloud: Any) -> dict[str, Any]:
    """Compare the fixed metadata endpoints, with at most one legacy fallback.

    Only a blocked CBC reference permits the fallback. No retry on auth or
    transport errors; no download of an unverified CDN and no device query.
    """
    if cloud is None:
        raise ValueError("no_existing_session")
    if any(logging.getLogger(name).isEnabledFor(logging.DEBUG)
           for name in ("midealocal.cloud", "aiohttp.client")):
        raise ValueError("cloud_debug_logging_enabled")
    cbc = await _audit_endpoint(cloud, ENDPOINT)
    # A blocked reference from the authenticated metadata API is a different
    # issue from a failed login. Try the documented legacy endpoint only for
    # the previously observed blocked-download case.
    if cbc["status"] != "download_host_or_url_not_verified":
        return {**cbc, "attempts": [cbc]}
    try:
        legacy = await _audit_endpoint(cloud, LEGACY_ENDPOINT)
    except Exception:
        # Keep the first evidence; never print exception text or relogin.
        return {**cbc, "attempts": [cbc], "legacy_status": "request_failed"}
    selected = legacy if legacy["status"] == "static_source_audited" else cbc
    return {**selected, "attempts": [cbc, legacy]}
