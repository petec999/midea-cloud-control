#!/usr/bin/env python3
"""One-shot NetHome Plus LAN diagnostic using Midea Connect's published client.

No account creation, pairing, writes, alternate accounts, or retries. Read only
the existing selected HA account and match the local Q18/0 discovery. The
upstream client is pinned by Git blob and never copied into this repository.
Only the three known login/token HTTP calls are permitted. No credentials,
device IDs, addresses, response bodies, or raw frames are reported.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import importlib.util
import json
import logging
from pathlib import Path
import re
import sys
import types

import httpx
from msmart.device.AC import command as ac

from cloud_new_transport import LanCredentials, _lan_udpid
from lan_read_transport import LanReadClient, LanReadError, discover_appliance

ROOT = Path(__file__).resolve().parent
UPSTREAM_BLOB = "77c70c4085d1b4b80cb1700ee0b791d6f91c8c1d"
SOURCE_MAX = 32 * 1024
HOSTS = frozenset({"mapp.appsmb.com", "mapp-eu.appsmb.com", "mapp-us.appsmb.com"})
PATHS = ("/v1/user/login/id/get", "/v1/user/login/new", "/v1/iot/secure/getToken")

spec = importlib.util.spec_from_file_location("_connect_probe_helpers", ROOT / "probe-cloud-new.py")
helpers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helpers)


class RequestGuard:
    """Bound even the pinned client's requests to the reviewed read-only flow."""
    def __init__(self):
        self.attempted = 0

    async def check(self, request):
        url = request.url
        if (self.attempted >= len(PATHS) or request.method != "POST"
                or url.scheme != "https" or url.host not in HOSTS
                or url.port not in (443, None) or url.username or url.password
                or url.query or url.fragment or url.path != PATHS[self.attempted]):
            raise ValueError("unexpected upstream request")
        # Authentication begins on the documented global service, not a guessed host.
        if self.attempted < 2 and url.host != "mapp.appsmb.com":
            raise ValueError("unexpected login host")
        self.attempted += 1


def load_pinned_client(path, expected_blob=UPSTREAM_BLOB):
    with Path(path).open("rb") as handle:
        raw = handle.read(SOURCE_MAX + 1)
    if len(raw) > SOURCE_MAX:
        raise ValueError("upstream file too large")
    digest = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
    if not hmac.compare_digest(digest, expected_blob):
        raise ValueError("upstream revision mismatch")
    module = types.ModuleType("_verified_nethome_connect")
    exec(compile(raw, "verified_nethome_account.py", "exec"), module.__dict__)
    return module


def sanitized_error(exc, stage):
    if isinstance(exc, LanReadError):
        return {**exc.details, "experiment_stage": stage}
    result = {"status": "timeout" if isinstance(exc, TimeoutError) else "failed",
              "stage": stage, "error_type": type(exc).__name__}
    if isinstance(exc, helpers.ConfigurationError):
        result["reason"] = exc.code
    code = getattr(exc, "code", None)
    if type(code) is int and abs(code) <= 1_000_000_000:
        result["cloud_error_code"] = code
    return result


async def run(config, source, *, discover=None, upstream_loader=None, lan_factory=None,
              http_transport=None):
    discover = discover or discover_appliance
    upstream_loader = upstream_loader or load_pinned_client
    lan_factory = lan_factory or LanReadClient
    guard = RequestGuard()
    report = {
        "experiment": "q18_nethome_connect",
        "status": "inconclusive",
        "scope": "configured_ha_entry_and_matching_local_discovery",
        "cloud": "NetHome Plus",
        "login": "not_run",
        "token_status": "not_run",
        "authorization": "not_run",
        "cloud_requests_attempted": 0,
        "authentication_attempts": 0,
        "read_attempts": 0,
        "device_writes": 0,
        "measurement_validation": "not_performed",
        "state_before": {"status": "not_run"},
        "group1": {"status": "not_run"},
        "state_after": {"status": "not_run"},
    }
    client = None
    stage = "configuration"
    try:
        credentials = helpers.load_ha_credentials(config, "Jaśminowa", "NetHome Plus")
        aid = credentials.appliance_id
        if not 0 < int(aid) < 2**48:
            raise ValueError("invalid selected LAN id")
        stage = "discovery"
        device = await discover(aid)
        report["discovery"] = device.safe_summary()
        if (device.version != 3 or device.protocol_model_code != "00000Q18"
                or device.protocol_subtype != 0 or device.model_metadata_conflict
                or device._appliance_id != aid):
            report["status"] = "unexpected_device_metadata"
            return report
        stage = "upstream_source"
        upstream = upstream_loader(source)
        async with httpx.AsyncClient(
                trust_env=False, follow_redirects=False, transport=http_transport,
                event_hooks={"request": [guard.check]}) as http:
            account = upstream.NetHomeAccountClient(http)
            stage = "login"
            report["login"] = "attempted"
            await account.check_login(credentials.account, credentials.password)
            report["login"] = "ok"
            del credentials
            stage = "token"
            report["token_status"] = "attempted"
            # One request, in the order documented by Midea Connect. No
            # second candidate after an API or authentication failure.
            token, key = await account.get_token(_lan_udpid(aid, "big"))
            if (type(token) is not str or re.fullmatch(r"[a-fA-F0-9]{128}", token) is None
                    or type(key) is not str or re.fullmatch(r"[a-fA-F0-9]{64}", key) is None):
                raise ValueError("invalid token response shape")
            report["token_status"] = "ok"
            pair = LanCredentials(aid, "big", bytes.fromhex(token), bytes.fromhex(key))
            del token, key, account
        stage = "authentication"
        client = lan_factory(device, pair, timeout=12)
        del pair
        report["authorization"] = "attempted"
        await client.authenticate()
        report["authorization"] = "ok"
        await asyncio.sleep(1)
        stage = "state_before"
        report["state_before"] = await helpers.read_once(
            client, aid, ac.GetStateCommand(), ac.StateResponse, helpers.STATE_FIELDS, 12, stage)
        if report["state_before"]["status"] != "ok":
            report["status"] = "authenticated_control_failed"
            return report
        await asyncio.sleep(1)
        stage = "group1"
        report["group1"] = await helpers.read_once(
            client, aid, ac.GetGroupDataCommand(1), ac.Group1Response, helpers.GROUP1_FIELDS, 12, stage)
        await asyncio.sleep(1)
        stage = "state_after"
        report["state_after"] = await helpers.read_once(
            client, aid, ac.GetStateCommand(), ac.StateResponse, helpers.STATE_FIELDS, 12, stage)
        report["status"] = "authenticated_read_trial_completed"
    except Exception as exc:
        report["failure"] = sanitized_error(exc, stage)
        if stage == "login":
            report["login"] = "failed"
        elif stage == "token":
            report["token_status"] = "failed"
        elif stage == "authentication":
            report["authorization"] = report["failure"]["status"]
    finally:
        report["cloud_requests_attempted"] = guard.attempted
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
    report = asyncio.run(run("/config", ROOT / "upstream_nethome_account.py"))
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report["authorization"] == "ok" else 2


if __name__ == "__main__":
    sys.exit(main())
