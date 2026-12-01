#!/usr/bin/env python3
"""Read-only inventory of old Midea V3 cache for one existing HA device.

Runs locally inside HA terminal. No cloud requests, no TCP or UDP, no device
writes, no files created and no credentials, IDs, addresses or names printed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import sys

CONFIG = Path("/config")
MAX_BYTES = 2 * 1024 * 1024

def load_private_json(path: Path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("unsafe_or_missing_file")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            raise ValueError("unexpected_file")
        contents = f.read(MAX_BYTES + 1)
    if len(contents) > MAX_BYTES:
        raise ValueError("unexpected_file")
    return json.loads(contents)

def matching_appliance_ids(data):
    entries = data.get("data", {}).get("entries", [])
    if not isinstance(entries, list):
        return []
    ids = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("domain") != "midea_cloud_control":
            continue
        d = entry.get("data", {})
        if not isinstance(d, dict) or d.get("appliance_name") != "Jaśminowa":
            continue
        value = d.get("appliance_id")
        if type(value) not in (int, str):
            continue
        s = str(value)
        if s.isascii() and s.isdecimal() and 0 < len(s) <= 16:
            ids.append(s)
    return list(dict.fromkeys(ids))

def credential_pair_present(obj):
    """Report only whether a JSON object stores a plausible pair together."""
    if not isinstance(obj, dict):
        return False
    lower = {str(k).lower(): v for k, v in obj.items()}
    for token_field, key_field in (("token", "key"), ("devicetoken", "devicekey")):
        token, key = lower.get(token_field), lower.get(key_field)
        if isinstance(token, str) and isinstance(key, str):
            if 16 <= len(token) <= 512 and 16 <= len(key) <= 512:
                return True
    # Some integrations nest auth material in one object.
    return any(credential_pair_present(v) for v in obj.values() if isinstance(v, dict))

def audit(config=CONFIG):
    try:
        core = load_private_json(config / ".storage" / "core.config_entries")
    except (OSError, ValueError, json.JSONDecodeError):
        return {"result": "config_entries_unreadable"}
    ids = matching_appliance_ids(core)
    if len(ids) != 1:
        return {"result": "target_missing_or_ambiguous"}
    root = config / ".storage" / "midea_ac_lan"
    if root.is_symlink():
        return {"result": "cache_path_unsafe"}
    if not root.is_dir():
        return {"result": "cache_directory_absent"}
    candidate = root / (ids[0] + ".json")
    if not candidate.exists():
        return {"result": "matching_cache_absent"}
    try:
        data = load_private_json(candidate)
    except (OSError, ValueError, json.JSONDecodeError):
        return {"result": "matching_cache_unreadable"}
    # A filename match must not be mistaken for proof of device authentication.
    return {
        "result": "matching_cache_present",
        "token_key_shape": "present_unverified" if credential_pair_present(data) else "not_found",
        "validity": "not_tested",
        "device_writes": 0,
        "cloud_requests": 0,
        "lan_requests": 0,
    }

if __name__ == "__main__":
    try:
        print(json.dumps(audit(), ensure_ascii=False))
    except Exception:
        # Never reveal paths, traceback or source data: they may contain secrets.
        print('{"result":"audit_error"}')
        sys.exit(1)
