#!/usr/bin/env python3
"""One owner-authorized local V3 default-method trial, no cloud login.

Uses the method 99 candidate from the pinned public midea-local source, without
executing that source or printing its contents. Only the appliance already
configured in HA is eligible. No alternate credentials, automatic retries,
pairing changes, writes to the appliance, or HA configuration changes.
"""
from __future__ import annotations

import argparse
import ast
import asyncio
import hashlib
import hmac
import importlib.util
import json
import logging
from pathlib import Path
import re
import sys

from cloud_new_transport import LanCredentials
from lan_read_transport import LanReadClient, LanReadError, discover_appliance
from msmart.device.AC import command as ac

UPSTREAM_BLOB = "8980f442de477264d977d4c96f209c95d9ee3bea"
MAX_SOURCE = 256 * 1024
ROOT = Path(__file__).resolve().parent


def load_helper(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cache = load_helper("_method99_cache", "audit-existing-v3-cache.py")
helpers = load_helper("_method99_probe_helpers", "probe-cloud-new.py")


def default_pair(source, expected_blob=UPSTREAM_BLOB):
    """Check exact pinned Git blob, parse only the known literal assignment."""
    with Path(source).open("rb") as handle:
        raw = handle.read(MAX_SOURCE + 1)
    if len(raw) > MAX_SOURCE:
        raise ValueError("unexpected upstream source size")
    blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
    if not hmac.compare_digest(blob, expected_blob):
        raise ValueError("unexpected upstream source revision")
    tree = ast.parse(raw)
    values = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "DEFAULT_KEYS" for t in node.targets
        ):
            values.append(ast.literal_eval(node.value))
    if len(values) != 1 or type(values[0]) is not dict:
        raise ValueError("missing default method")
    entry = values[0].get(99)
    if type(entry) is not dict or set(entry) != {"token", "key"}:
        raise ValueError("unexpected method shape")
    token, key = entry["token"], entry["key"]
    if (type(token) is not str or re.fullmatch(r"[0-9a-fA-F]{128}", token) is None
            or type(key) is not str or re.fullmatch(r"[0-9a-fA-F]{64}", key) is None):
        raise ValueError("unexpected method shape")
    return bytes.fromhex(token), bytes.fromhex(key)


def selected_id(config):
    matches = cache.matching_appliance_ids(
        cache.load_private_json(Path(config) / ".storage" / "core.config_entries"))
    if len(matches) != 1:
        raise ValueError("selected appliance missing or ambiguous")
    return helpers.canonical_id(matches[0])


def safe_failure(exc, stage):
    if isinstance(exc, LanReadError):
        return {**exc.details, "experiment_stage": stage}
    return {"status": "timeout" if isinstance(exc, TimeoutError) else "failed",
            "stage": stage, "error_type": type(exc).__name__}


async def run(config, source, *, discovery=None, client_factory=None, pair_loader=None):
    discovery = discovery or discover_appliance
    client_factory = client_factory or LanReadClient
    pair_loader = pair_loader or default_pair
    report = {
        "experiment": "q18_local_method99",
        "status": "inconclusive",
        "authorization": "not_run",
        "cloud_requests": 0,
        "device_writes": 0,
        "authentication_attempts": 0,
        "read_attempts": 0,
        "state_before": {"status": "not_run"},
        "group1": {"status": "not_run"},
        "state_after": {"status": "not_run"},
        "measurement_validation": "not_performed",
    }
    client = None
    stage = "configuration"
    try:
        aid = selected_id(config)
        stage = "default_method_source"
        token, key = pair_loader(source)
        stage = "discovery"
        device = await discovery(aid)
        report["discovery"] = device.safe_summary()
        if (device.version != 3 or device.protocol_model_code != "00000Q18"
                or device.protocol_subtype != 0 or device.model_metadata_conflict):
            report["status"] = "unexpected_device_metadata"
            return report
        # The existing record's endian field is unused for this built-in
        # method; it does not mean the pair was derived from a cloud UDP ID.
        credentials = LanCredentials(aid, "little", token, key)
        del token, key
        client = client_factory(device, credentials, timeout=12)
        del credentials
        stage = "authentication"
        report["authorization"] = "attempted"
        await client.authenticate()
        report["authorization"] = "ok"
        await asyncio.sleep(1)
        stage = "state_before"
        report["state_before"] = await helpers.read_once(
            client, aid, ac.GetStateCommand(), ac.StateResponse,
            helpers.STATE_FIELDS, 12, stage)
        if report["state_before"]["status"] != "ok":
            report["status"] = "authenticated_control_failed"
            return report
        await asyncio.sleep(1)
        stage = "group1"
        report["group1"] = await helpers.read_once(
            client, aid, ac.GetGroupDataCommand(1), ac.Group1Response,
            helpers.GROUP1_FIELDS, 12, stage)
        await asyncio.sleep(1)
        stage = "state_after"
        report["state_after"] = await helpers.read_once(
            client, aid, ac.GetStateCommand(), ac.StateResponse,
            helpers.STATE_FIELDS, 12, stage)
        report["status"] = "authenticated_read_trial_completed"
    except Exception as exc:
        report["failure"] = safe_failure(exc, stage)
        if stage == "authentication":
            report["authorization"] = report["failure"]["status"]
    finally:
        if client is not None:
            report.update(client.safe_summary())
            try:
                await client.close()
            except Exception:
                report["cleanup"] = "failed"
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-once", action="store_true")
    args = parser.parse_args()
    if not args.run_once:
        parser.error("--run-once is required")
    logging.disable(logging.CRITICAL)
    report = asyncio.run(run("/config", ROOT / "upstream_midealocal_cloud.py"))
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report["authorization"] == "ok" else 2


if __name__ == "__main__":
    sys.exit(main())
