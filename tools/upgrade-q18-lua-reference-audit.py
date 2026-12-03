#!/usr/bin/env python3
"""Upgrade only the installed static Lua audit helper; dry-run by default."""
from __future__ import annotations

import argparse
import ast
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import tempfile

ROOT = Path("/config/custom_components/midea_cloud_control")
BACKUPS = Path("/config/midea-diagnostics/lua-audit-reference-backups")
FILENAME = "q18_lua_audit.py"
OLD_BLOB = "d6107b96a7c66744a4befd7a0187e5cbd45d2b1a"
METADATA_BLOB = "3da54990b7523210786f0c72efb7263d6efce2e2"
MODULE = "\"\"\"Read the vendor's model-only protocol definition; never execute Lua.\n\nThe authenticated metadata lookup is the existing Q18/0 diagnostic.\nThe separate CDN GET carries no account credentials, cookies or session\nheaders. Unknown hosts, redirects and nonpublic DNS answers fail closed.\nCBC decoding uses the public NetHome application constant, not user keys.\n\"\"\"\nfrom __future__ import annotations\n\nimport asyncio\nimport hashlib\nimport ipaddress\nimport logging\nimport re\nfrom typing import Any\nfrom urllib.parse import urlsplit\n\nimport aiohttp\nfrom aiohttp.resolver import ThreadedResolver\nfrom Crypto.Cipher import AES\nfrom Crypto.Util.Padding import unpad\nfrom midealocal.cloud import SUPPORTED_CLOUDS\nfrom yarl import URL\n\nfrom .q18_lua_metadata import ENDPOINT, lookup_fields, summarize_metadata\n\nMODE = \"q18_lua_source_audit\"\nLEGACY_ENDPOINT = \"/v1/appliance/protocol/lua/luaGet\"\nMAX_CIPHERTEXT = 2_000_000\nVENDOR_DOMAINS = (\"appsmb.com\", \"smartmidea.net\", \"midea.com\", \"midea.cn\")\nARCHIVE_BLOBS = {\n    \"a4337bb2d92cecf525c8b9310aa51d5baea3de11\",\n    \"bbda09b703a9b65615666f7cadb0805d120e4e9c\",\n}\nARCHIVE_QUERY_NAMES = frozenset([\"a0_query\",\"all_first_frame\",\"all_second_frame\",\"anion\",\"auto_prevent_straight_wind\",\"auto_temp_down\",\"auto_temp_up\",\"body_check\",\"buzzer\",\"child_prevent_cold_wind\",\"comfort_power_save\",\"comfort_sleep\",\"cool_hot_sense\",\"cool_temp_down\",\"cool_temp_up\",\"current_work_time\",\"cvp\",\"dr_time\",\"dr_time_hour\",\"dry\",\"eco\",\"error_code_query\",\"even_wind\",\"extreme_wind\",\"fa_no_wind_sense\",\"face_register\",\"filter_value\",\"fresh_air\",\"fresh_filter_time_total\",\"fresh_filter_time_use\",\"fresh_filter_timeout\",\"fresh_filter_timeout_ae2\",\"group_data_five\",\"group_data_four\",\"guide_strip_type\",\"has_cool_heat_amount\",\"has_icheck\",\"heat_temp_down\",\"heat_temp_up\",\"high_temperature_monitor\",\"ieco_switch\",\"independent_ptc\",\"indoor_humidity\",\"indoor_temperature\",\"intelligent_control\",\"intelligent_wind\",\"jet_cool\",\"kick_quilt\",\"main_horizontal_guide_strip_1\",\"main_horizontal_guide_strip_2\",\"main_horizontal_guide_strip_3\",\"main_horizontal_guide_strip_4\",\"mito_cool\",\"mito_heat\",\"mode\",\"mode_query\",\"natural_wind\",\"no_wind_sense\",\"nobody_energy_save\",\"operating_time\",\"outdoor_temperature\",\"parent_control\",\"pm25_value\",\"power\",\"power_off_time_value\",\"power_off_timer\",\"power_on_time_value\",\"power_on_timer\",\"power_saving\",\"pre_cool_hot\",\"prevent_cold\",\"prevent_straight_wind\",\"prevent_straight_wind_flag\",\"prevent_straight_wind_lr\",\"prevent_straight_wind_select\",\"prevent_super_cool\",\"ptc\",\"purifier\",\"rate_select\",\"remote_control_lock\",\"screen_display\",\"screen_display_now\",\"security\",\"self_clean\",\"single_tuyere\",\"small_temperature\",\"sound\",\"strong_wind\",\"sup_horizontal_guide_strip_1\",\"sup_horizontal_guide_strip_2\",\"sup_horizontal_guide_strip_3\",\"sup_horizontal_guide_strip_4\",\"temperature\",\"tubro\",\"twins_machine\",\"voice_control\",\"voice_control_new\",\"volume_control\",\"water_pump\",\"water_washing\",\"wind_around\",\"wind_avoid\",\"wind_speed\",\"wind_straight\",\"wind_swing_lr\",\"wind_swing_lr_angle\",\"wind_swing_lr_under\",\"wind_swing_ud\",\"wind_swing_ud_angle\",\"yb_wind_avoid\"])\nENGINEERING_NAMES = frozenset({\n    \"fr\", \"ft\", \"t2\", \"t3\", \"tp\", \"compressor_frequency\",\n    \"target_compressor_frequency\", \"compressor_freq\", \"comp_run_freq\",\n    \"compressor_speed\", \"compressor_target_frequency\", \"defrost\",\n    \"defrosting\", \"indoor_coil_temperature\", \"outdoor_coil_temperature\",\n    \"discharge_temperature\", \"indoor_fan_speed\", \"outdoor_fan_speed\",\n    \"compressor_current\", \"compressor_voltage\", \"compressor_power\",\n    \"real_time_power\", \"real_time_power_10\", \"current_humidity\",\n})\n\nLONG_OPEN = re.compile(r\"\\[(=*)\\[\")\nSHORT_STRING = re.compile(r\"\"\"(?:\"(?:\\\\[\\s\\S]|[^\"\\\\])*\"|'(?:\\\\[\\s\\S]|[^'\\\\])*')\"\"\")\nWORD = re.compile(r\"[A-Za-z_][A-Za-z0-9_]*\")\nNUMBER = re.compile(r\"0[xX][0-9a-fA-F]+|(?:\\d+(?:\\.(?!\\.)\\d*)?|\\.\\d+)(?:[eE][+-]?\\d+)?\")\nSPACE = re.compile(r\"\\s+\")\n\n\ndef tokens(source: str) -> list[tuple[str, str]]:\n    \"\"\"Small static Lua lexer, not a Lua interpreter or syntax validator.\"\"\"\n    result = []\n    pos = 0\n    source = source.lstrip(\"\\ufeff\")\n    while pos < len(source):\n        if m := SPACE.match(source, pos):\n            pos = m.end()\n            continue\n        comment = source.startswith(\"--\", pos)\n        start = pos + 2 if comment else pos\n        long = LONG_OPEN.match(source, start)\n        if long:\n            close = \"]\" + long.group(1) + \"]\"\n            end = source.find(close, long.end())\n            if end < 0:\n                raise ValueError(\"unterminated_lua_long_literal\")\n            if not comment:\n                result.append((\"string\", source[long.end():end]))\n            pos = end + len(close)\n            continue\n        if comment:\n            end = source.find(\"\\n\", start)\n            pos = len(source) if end < 0 else end + 1\n            continue\n        if m := SHORT_STRING.match(source, pos):\n            result.append((\"string\", m.group()[1:-1]))\n        elif m := WORD.match(source, pos):\n            result.append((\"word\", m.group()))\n        elif m := NUMBER.match(source, pos):\n            result.append((\"number\", m.group()))\n        else:\n            c = source[pos]\n            if c in (\"'\", '\"'):\n                raise ValueError(\"unterminated_lua_string\")\n            if source.startswith(\"==\", pos):\n                result.append((\"symbol\", \"==\"))\n                pos += 2\n            elif c in \"+-*/%^#=<>~;:,().{}[]\":\n                result.append((\"symbol\", c))\n                pos += 1\n            else:\n                raise ValueError(\"unrecognized_lua_token\")\n            continue\n        pos = m.end()\n    return result\n\n\ndef blob_id(data: bytes) -> str:\n    return hashlib.sha1(f\"blob {len(data)}\\0\".encode() + data, usedforsecurity=False).hexdigest()\n\n\ndef inspect_source(source: str) -> dict[str, Any]:\n    \"\"\"Summarize recognized static patterns, not runtime capability claims.\"\"\"\n    lexed = tokens(source)\n    raw = source.encode(\"utf-8\")\n    normalized = source.replace(\"\\r\\n\", \"\\n\")\n    with_header = 'local bit = require \"bit\"\\n' + normalized\n    forms = {raw, normalized.encode(), with_header.encode(),\n             with_header.replace(\"\\n\", \"\\r\\n\").encode()}\n    functions = {\n        lexed[i+1][1] for i, t in enumerate(lexed[:-1])\n        if t == (\"word\", \"function\") and lexed[i+1][0] == \"word\"\n    }\n    query_positions = [\n        (i, lexed[i+2][1])\n        for i in range(len(lexed)-2)\n        if lexed[i:i+2] == [(\"word\", \"queryType\"), (\"symbol\", \"==\")]\n        and lexed[i+2][0] == \"string\"\n    ]\n    selectors = set()\n    for i, _name in query_positions:\n        # Recognize the literal 41 21 01 4x C1-group query construction\n        # only inside this branch. No commands are built or sent.\n        assignments = {}\n        for j in range(i+3, min(i+220, len(lexed)-5)):\n            if lexed[j] in ((\"word\", \"elseif\"), (\"word\", \"else\")):\n                break\n            if (lexed[j] == (\"word\", \"bodyBytes\")\n                and lexed[j+1] == (\"symbol\", \"[\")\n                and lexed[j+2][0] == \"number\"\n                and lexed[j+3:j+5] == [(\"symbol\", \"]\"), (\"symbol\", \"=\")]\n                and lexed[j+5][0] == \"number\"):\n                try:\n                    idx = int(lexed[j+2][1], 0)\n                    val = int(lexed[j+5][1], 0)\n                except ValueError:\n                    continue\n                if idx in range(4):\n                    if idx in assignments and assignments[idx] != val:\n                        assignments[idx] = -1\n                    else:\n                        assignments[idx] = val\n        if tuple(assignments.get(k) for k in range(3)) == (0x41, 0x21, 1):\n            tag = assignments.get(3, -1)\n            if 0x40 <= tag <= 0x4f:\n                selectors.add(tag & 15)\n    query_names = {name for _, name in query_positions}\n    keys = {\n        lexed[i+2][1].lower()\n        for i in range(len(lexed)-3)\n        if lexed[i] in ((\"word\", \"keyP\"), (\"word\", \"streams\"))\n        and lexed[i+1] == (\"symbol\", \"[\") and lexed[i+2][0] == \"string\"\n        and lexed[i+3] == (\"symbol\", \"]\")\n    }\n    recognized = {\"jsonToData\", \"dataToJson\", \"binToModel\"} <= functions\n    return {\n        \"status\": \"static_source_audited\" if recognized else \"unrecognized_protocol_structure\",\n        \"source_bytes\": len(raw),\n        \"source_sha256\": hashlib.sha256(raw).hexdigest(),\n        \"matches_public_archive_blob\": any(blob_id(x) in ARCHIVE_BLOBS for x in forms),\n        \"recognized_legacy_structure\": recognized,\n        \"named_query_count\": len(query_names),\n        \"query_names_added_count\": len(query_names - ARCHIVE_QUERY_NAMES),\n        \"query_names_missing_count\": len(ARCHIVE_QUERY_NAMES - query_names),\n        \"literal_c1_groups\": sorted(selectors),\n        \"additional_literal_c1_groups\": sorted(selectors - {4, 5}),\n        \"engineering_key_candidates\": sorted(keys & ENGINEERING_NAMES),\n        \"engineering_query_candidates\": sorted({x.lower() for x in query_names} & ENGINEERING_NAMES),\n        \"model_binding_verified\": False,\n        \"physical_measurements\": False,\n    }\n\n\ndef vendor_url(value: Any) -> URL | None:\n    if (not isinstance(value, str) or not 1 <= len(value) <= 8192\n            or not value.isascii() or any(ord(c) <= 32 or ord(c) == 127 for c in value)\n            or \"\\\\\" in value):\n        return None\n    try:\n        split = urlsplit(value)\n        url = URL(value, encoded=True)\n        host = split.hostname\n        if (split.scheme != \"https\" or not host or url.host != host\n                or split.username is not None or split.password is not None\n                or split.fragment or split.port not in (None, 443)\n                or url.port != 443 or not split.path or split.path == \"/\"):\n            return None\n        if not any(host == d or host.endswith(\".\" + d) for d in VENDOR_DOMAINS):\n            return None\n        return url\n    except (ValueError, TypeError, UnicodeError):\n        return None\n\n\ndef reference_shape(response: Any) -> dict[str, Any]:\n    \"\"\"Describe only fixed categories; never return a full URL or filename.\n\n    Public vendor-branded CDN hostname hints are limited to simple DNS labels,\n    not opaque IDs. A hint is not an allowlist entry or ownership proof.\n    \"\"\"\n    result = {\n        \"filename_shape\": \"missing\",\n        \"url_scheme\": \"missing\",\n        \"host_family\": \"unknown\",\n        \"url_rejection\": \"missing_reference\",\n    }\n    if not isinstance(response, dict):\n        return result\n    name = response.get(\"fileName\")\n    if name is not None:\n        if not isinstance(name, str):\n            result[\"filename_shape\"] = \"nonstring\"\n        elif not name:\n            result[\"filename_shape\"] = \"empty\"\n        elif re.fullmatch(r\"T_0000_AC_00000Q18_[0-9]{10}\\.lua\", name):\n            result[\"filename_shape\"] = \"q18_named_revision\"\n        elif \"00000Q18\" in name.upper():\n            result[\"filename_shape\"] = \"q18_other_format\"\n        elif name.lower().endswith(\".lua\"):\n            result[\"filename_shape\"] = \"other_lua_name\"\n        else:\n            result[\"filename_shape\"] = \"other_format\"\n    value = response.get(\"url\")\n    if not isinstance(value, str) or not value:\n        return result\n    if len(value) > 8192 or not value.isascii() or any(\n        ord(c) <= 32 or ord(c) == 127 for c in value\n    ) or \"\\\\\" in value:\n        result[\"url_rejection\"] = \"invalid_characters_or_length\"\n        return result\n    try:\n        split = urlsplit(value)\n        host = split.hostname\n        scheme = split.scheme\n        result[\"url_scheme\"] = scheme if scheme in (\"http\", \"https\") else \"relative_or_other\"\n        if host:\n            for domain in VENDOR_DOMAINS:\n                if host == domain or host.endswith(\".\" + domain):\n                    result[\"host_family\"] = domain\n                    break\n            else:\n                for domain, family in (\n                    (\"amazonaws.com\", \"aws\"),\n                    (\"amazonaws.com.cn\", \"aws_china\"),\n                    (\"cloudfront.net\", \"cloudfront\"),\n                    (\"aliyuncs.com\", \"aliyun\"),\n                    (\"myqcloud.com\", \"tencent\"),\n                    (\"midea.com.cn\", \"midea_cn_not_allowlisted\"),\n                ):\n                    if host == domain or host.endswith(\".\" + domain):\n                        result[\"host_family\"] = family\n                        # Only static brand-labelled hostnames; no numeric\n                        # identifiers except ordinary AWS region suffixes.\n                        if (re.fullmatch(r\"(?:[a-z][a-z-]{0,62}\\.)+(?:com|net|cn)\", host)\n                                and any(x in host.split(\".\")[0] for x in\n                                        (\"midea\", \"appsmb\", \"nethome\"))):\n                            result[\"vendor_branded_host_hint\"] = host\n                        break\n                else:\n                    try:\n                        ipaddress.ip_address(host)\n                    except ValueError:\n                        result[\"host_family\"] = \"other_dns\"\n                    else:\n                        result[\"host_family\"] = \"ip_literal\"\n        if not host:\n            reason = \"missing_host\"\n        elif split.username is not None or split.password is not None:\n            reason = \"userinfo_not_allowed\"\n        elif split.fragment:\n            reason = \"fragment_not_allowed\"\n        elif scheme != \"https\":\n            reason = \"non_https\"\n        elif split.port not in (None, 443):\n            reason = \"unexpected_port\"\n        elif not split.path or split.path == \"/\":\n            reason = \"missing_file_path\"\n        elif result[\"host_family\"] not in VENDOR_DOMAINS:\n            reason = \"host_not_allowlisted\"\n        elif vendor_url(value) is None:\n            reason = \"parser_disagreement\"\n        else:\n            reason = None\n        result[\"url_rejection\"] = reason\n    except (ValueError, TypeError, UnicodeError):\n        result[\"url_rejection\"] = \"malformed_url\"\n    return result\n\n\nclass PublicResolver(ThreadedResolver):\n    \"\"\"Reject private/link-local/loopback DNS answers at actual connect time.\"\"\"\n    async def resolve(self, host, port=0, family=0):\n        answers = await super().resolve(host, port, family)\n        if not answers or any(\n            not ipaddress.ip_address(answer[\"host\"]).is_global\n            or ipaddress.ip_address(answer[\"host\"]).is_multicast\n            or ipaddress.ip_address(answer[\"host\"]).is_reserved\n            for answer in answers\n        ):\n            raise OSError(\"nonpublic_vendor_dns\")\n        return answers\n\n\nasync def download_definition(url: URL) -> bytes:\n    \"\"\"Bounded anonymous HTTPS GET; never follow redirects.\"\"\"\n    resolver = PublicResolver()\n    try:\n        connector = aiohttp.TCPConnector(resolver=resolver, use_dns_cache=False)\n        async with aiohttp.ClientSession(\n            connector=connector, cookie_jar=aiohttp.DummyCookieJar(),\n            trust_env=False, auto_decompress=False,\n            timeout=aiohttp.ClientTimeout(total=10),\n            headers={\"Accept-Encoding\": \"identity\"},\n        ) as session:\n            async with session.get(url, allow_redirects=False) as response:\n                if response.status != 200:\n                    raise ValueError(\"definition_http_rejected\")\n                if response.headers.get(\"Content-Encoding\", \"identity\").lower() != \"identity\":\n                    raise ValueError(\"unexpected_content_encoding\")\n                if response.content_length is not None and response.content_length > MAX_CIPHERTEXT:\n                    raise ValueError(\"definition_too_large\")\n                data = bytearray()\n                async for chunk in response.content.iter_chunked(16384):\n                    data.extend(chunk)\n                    if len(data) > MAX_CIPHERTEXT:\n                        raise ValueError(\"definition_too_large\")\n                return bytes(data)\n    finally:\n        await resolver.close()\n\n\ndef decode_definition(raw: bytes, *, legacy: bool = False) -> str:\n    \"\"\"Vendor CBC or legacy ECB format; only the public app constant is used.\"\"\"\n    if not raw or len(raw) > MAX_CIPHERTEXT:\n        raise ValueError(\"invalid_ciphertext_size\")\n    data = raw.strip()\n    if not re.fullmatch(rb\"[0-9A-Fa-f]+\", data) or len(data) % 32:\n        raise ValueError(\"unexpected_ciphertext_format\")\n    app_key = str(SUPPORTED_CLOUDS[\"NetHome Plus\"][\"app_key\"])\n    if legacy:\n        digest = hashlib.md5(app_key.encode(\"ascii\"), usedforsecurity=False).hexdigest()\n        cipher = AES.new(digest[:16].encode(\"ascii\"), AES.MODE_ECB)\n    else:\n        digest = hashlib.sha256(app_key.encode(\"ascii\")).hexdigest()\n        cipher = AES.new(digest[:16].encode(\"ascii\"), AES.MODE_CBC,\n                         iv=digest[16:32].encode(\"ascii\"))\n    return unpad(cipher.decrypt(bytes.fromhex(data.decode(\"ascii\"))), 16).decode(\"utf-8\")\n\n\nasync def _audit_endpoint(cloud: Any, endpoint: str) -> dict[str, Any]:\n    data = cloud._make_general_data()\n    if not isinstance(data, dict):\n        raise ValueError(\"unsupported_cloud_client\")\n    response = await asyncio.wait_for(cloud._api_request(\n        endpoint=endpoint, data={**data, **lookup_fields()}, raise_for_error=True\n    ), timeout=12)\n    result = summarize_metadata(response)\n    result[\"mode\"] = MODE\n    result[\"endpoint\"] = \"legacy\" if endpoint == LEGACY_ENDPOINT else \"cbc\"\n    result.update(reference_shape(response))\n    if not isinstance(response, dict) or not result[\"download_reference_present\"]:\n        return result\n    name = response.get(\"fileName\")\n    result[\"filename_mentions_q18\"] = isinstance(name, str) and \"00000Q18\" in name.upper()\n    url = vendor_url(response.get(\"url\"))\n    if url is None:\n        result[\"status\"] = \"download_host_or_url_not_verified\"\n        return result\n    try:\n        content = await download_definition(url)\n    except (aiohttp.ClientError, OSError, ValueError, TimeoutError):\n        result[\"status\"] = \"definition_download_failed\"\n        return result\n    try:\n        source = decode_definition(content, legacy=(endpoint == LEGACY_ENDPOINT))\n        result.update(inspect_source(source))\n    except (ValueError, UnicodeError):\n        result[\"status\"] = \"definition_decode_or_static_parse_failed\"\n    return result\n\n\nasync def audit_definition(cloud: Any) -> dict[str, Any]:\n    \"\"\"Compare the fixed metadata endpoints, with at most one legacy fallback.\n\n    Only a blocked CBC reference permits the fallback. No retry on auth or\n    transport errors; no download of an unverified CDN and no device query.\n    \"\"\"\n    if cloud is None:\n        raise ValueError(\"no_existing_session\")\n    if any(logging.getLogger(name).isEnabledFor(logging.DEBUG)\n           for name in (\"midealocal.cloud\", \"aiohttp.client\")):\n        raise ValueError(\"cloud_debug_logging_enabled\")\n    cbc = await _audit_endpoint(cloud, ENDPOINT)\n    # A blocked reference from the authenticated metadata API is a different\n    # issue from a failed login. Try the documented legacy endpoint only for\n    # the previously observed blocked-download case.\n    if cbc[\"status\"] != \"download_host_or_url_not_verified\":\n        return {**cbc, \"attempts\": [cbc]}\n    try:\n        legacy = await _audit_endpoint(cloud, LEGACY_ENDPOINT)\n    except Exception:\n        # Keep the first evidence; never print exception text or relogin.\n        return {**cbc, \"attempts\": [cbc], \"legacy_status\": \"request_failed\"}\n    selected = legacy if legacy[\"status\"] == \"static_source_audited\" else cbc\n    return {**selected, \"attempts\": [cbc, legacy]}\n"


def read_regular(path: Path) -> bytes | None:
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f"Unsafe file: {path.name}")
    if not path.exists():
        return None
    if path.stat().st_size > 256_000:
        raise ValueError(f"Unexpected size: {path.name}")
    return path.read_bytes()



def blob(data: bytes | None) -> str | None:
    if data is None:
        return None
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()


def plan(root: Path = ROOT):
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Unsafe or missing integration directory")
    if blob(read_regular(root / "q18_lua_metadata.py")) != METADATA_BLOB:
        raise ValueError("Metadata prerequisite missing or changed")
    old = read_regular(root / FILENAME)
    new = MODULE.encode("utf-8")
    ast.parse(MODULE)
    if old == new:
        return {}
    if blob(old) != OLD_BLOB:
        raise ValueError("Unexpected audit helper; no local changes made")
    for filename, marker in (
        ("client.py", b"return await audit_definition(self._cloud)"),
        ("__init__.py", b"LUA_AUDIT_MODE"),
        ("services.yaml", b"value: q18_lua_source_audit"),
    ):
        data = read_regular(root / filename)
        if not data or data.count(marker) != 1 and filename != "__init__.py":
            raise ValueError("Audit integration prerequisite missing")
        if marker not in data:
            raise ValueError("Audit integration prerequisite missing")
    return {FILENAME: (old, new)}


def atomic(path: Path, data: bytes, mode: int):
    fd, filename = tempfile.mkstemp(prefix=".q18-lua-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.chmod(filename, mode)
        os.replace(filename, path)
    finally:
        Path(filename).unlink(missing_ok=True)


def apply(root: Path, backups: Path, changes, check):
    if not changes:
        return None
    if backups.is_symlink():
        raise ValueError("Unsafe backup directory")
    backups.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix="source-audit-", dir=backups))
    modes = {}
    for name, (old, _) in changes.items():
        path = root / name
        if read_regular(path) != old:
            raise ValueError("Local files changed before backup")
        modes[name] = stat.S_IMODE(path.stat().st_mode) if old is not None else 0o644
        atomic(backup / (name if old is not None else name + ".absent"),
               old if old is not None else b"", 0o600)
    written = []
    try:
        for name, (old, new) in changes.items():
            path = root / name
            if read_regular(path) != old:
                raise ValueError("Local files changed during install")
            atomic(path, new, modes[name])
            written.append(name)
        check()
    except BaseException:
        for name in reversed(written):
            old, new = changes[name]
            path = root / name
            # Don't overwrite an unrelated concurrent edit.
            if read_regular(path) != new:
                raise RuntimeError(f"Concurrent edit during rollback; restore private backup: {backup}") from None
            if old is None:
                path.unlink()
            else:
                atomic(path, old, modes[name])
        raise
    return backup


def check_ha():
    subprocess.run(["ha", "core", "check"], timeout=180, check=True, capture_output=True)



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    changes = plan()
    if not changes:
        print("Already upgraded; no files changed.")
    elif not args.apply:
        print("Preflight passed; no files changed.")
    else:
        backup = apply(ROOT, BACKUPS, changes, check_ha)
        print("Audit helper upgraded; configuration check passed. Backup:", backup)
        print("Restart HA Core explicitly to load the new code.")


if __name__ == "__main__":
    main()
