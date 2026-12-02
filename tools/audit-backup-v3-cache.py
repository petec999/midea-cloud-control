#!/usr/bin/env python3
"""Read-only inventory of owner-local HA backups for known Midea LAN cache files.

Never extracts archives, prints identifiers/credentials, decrypts backups,
restores data, contacts the network, or opens a device connection. A filename
match is a candidate, not proof of usable credentials.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path, PurePosixPath
import stat
import tarfile

SPEC = importlib.util.spec_from_file_location(
    "_live_cache", Path(__file__).with_name("audit-existing-v3-cache.py"))
LIVE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(LIVE)

ROOTS = (Path("/backup"), Path("/config/backups"))
MAX_ARCHIVES = 12
MAX_ARCHIVE = 512 * 1024**2
MAX_EXPANDED = 768 * 1024**2
MAX_MEMBERS = 40000


def inspect_config_tar(fileobj, target):
    """Scan only archive member names; do not extract or read cache contents."""
    result = {"matching_cache_path": False, "other_cache_inventory": False}
    try:
        with tarfile.open(fileobj=fileobj, mode="r|*") as archive:
            for index, member in enumerate(archive):
                if index >= MAX_MEMBERS or member.offset_data + member.size > MAX_EXPANDED:
                    return {**result, "status": "scan_limit"}
                if not member.isfile():
                    continue
                parts = PurePosixPath(member.name).parts
                if len(parts) >= 3 and parts[-3:] == (
                    ".storage", "midea_ac_lan", target + ".json"
                ):
                    result["matching_cache_path"] = True
                if parts[-1:] == ("midea-devices.json",):
                    result["other_cache_inventory"] = True
        return {**result, "status": "inspected"}
    except (OSError, EOFError, tarfile.TarError, ValueError):
        return {**result, "status": "unreadable_or_encrypted"}


def inspect_backup(path, target):
    try:
        if path.is_symlink() or not stat.S_ISREG(path.stat().st_mode):
            return {"status": "skipped_unsafe"}
        if path.stat().st_size > MAX_ARCHIVE:
            return {"status": "skipped_size"}
        with tarfile.open(path, mode="r|*") as archive:
            for index, member in enumerate(archive):
                if index >= MAX_MEMBERS or member.offset_data + member.size > MAX_EXPANDED:
                    return {"status": "scan_limit"}
                if not member.isfile():
                    continue
                if PurePosixPath(member.name).name in (
                    "homeassistant.tar.gz", "homeassistant.tar"
                ):
                    inner = archive.extractfile(member)
                    if inner is None:
                        return {"status": "unreadable_or_encrypted"}
                    with inner:
                        return inspect_config_tar(inner, target)
        return {"status": "no_config_archive"}
    except (OSError, EOFError, tarfile.TarError, ValueError):
        return {"status": "unreadable_or_encrypted"}


def audit(config=LIVE.CONFIG, roots=ROOTS):
    try:
        core = LIVE.load_private_json(config / ".storage" / "core.config_entries")
        ids = LIVE.matching_appliance_ids(core)
    except (OSError, ValueError, TypeError, AttributeError):
        return {"status": "config_unreadable"}
    if len(ids) != 1:
        return {"status": "target_missing_or_ambiguous"}
    candidates = []
    readable_roots = 0
    for root in roots:
        try:
            if root.is_symlink() or not root.is_dir():
                continue
            readable_roots += 1
            for path in root.glob("*.tar"):
                if not path.is_symlink() and path.is_file():
                    info = path.stat()
                    candidates.append((info.st_mtime, info.st_size, path))
        except OSError:
            continue
    candidates.sort(key=lambda item: item[0])
    eligible = [x for x in candidates if x[1] <= MAX_ARCHIVE]
    # Sample oldest and newest backups, rather than only the recent ones.
    selected = eligible if len(eligible) <= MAX_ARCHIVES else (
        eligible[:MAX_ARCHIVES // 2] + eligible[-MAX_ARCHIVES // 2:]
    )
    results = [inspect_backup(path, ids[0]) for _, _, path in selected]
    counts = {}
    for result in results:
        status = result["status"]
        counts[status] = counts.get(status, 0) + 1
    return {
        "status": "inventory_only",
        "readable_backup_directories": readable_roots,
        "local_archives_found": len(candidates),
        "archives_sampled": len(selected),
        "archives_over_size_limit": len(candidates) - len(eligible),
        "eligible_archives_not_sampled": len(eligible) - len(selected),
        "results": counts,
        "matching_cache_archives": sum(bool(r.get("matching_cache_path")) for r in results),
        "other_cache_inventory_archives": sum(bool(r.get("other_cache_inventory")) for r in results),
        "credentials_read_from_backups": False,
        "credential_validity": "not_tested",
        "remote_backup_storage_checked": False,
        "cloud_requests": 0,
        "lan_requests": 0,
    }


if __name__ == "__main__":
    try:
        print(json.dumps(audit(), ensure_ascii=False, indent=2))
    except Exception:
        print('{"status":"inventory_error"}')
