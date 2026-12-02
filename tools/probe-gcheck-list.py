#!/usr/bin/env python3
"""One explicitly requested experimental gcheck group-list query.

Uses the existing NetHome Plus /new client. No pairing, HA edits, binary
device frames, active Check, singleGroup, or retries. The outer route and
field mapping are static-analysis candidates, not a proven vendor contract.
A fresh login is required because the legacy HA session lacks the /new IV.
Only a sanitized result is printed; credentials stay on the HA host.
"""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
from pathlib import Path
import sys
import time

import aiohttp

from cloud_new_transport import NewCloudClient, NewCloudError, _decrypt_text
from gcheck_group_list import candidate_app2base_fields, parse_group_list

ENDPOINT = "/v1/app2base/data/transmit/new"

# Reuse the reviewed local config loader and redacted error formatter.
spec = importlib.util.spec_from_file_location(
    "_gcheck_probe_helpers", Path(__file__).with_name("probe-cloud-new.py"))
helpers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helpers)

class GroupRequestTrace:
    """Record timing and HTTP status only, never URL, headers or body."""

    def __init__(self):
        self.events = []
        self.config = aiohttp.TraceConfig()
        self.config.on_request_start.append(self.start)
        for signal, label in (
            (self.config.on_connection_queued_start, "connection_queued"),
            (self.config.on_connection_create_start, "connecting"),
            (self.config.on_connection_create_end, "connected"),
            (self.config.on_connection_reuseconn, "connection_reused"),
            (self.config.on_request_headers_sent, "request_headers_sent"),
            (self.config.on_request_chunk_sent, "request_body_chunk_sent"),
            (self.config.on_request_end, "response_headers_received"),
            (self.config.on_request_exception, "request_exception"),
        ):
            signal.append(self.callback(label))

    async def start(self, session, ctx, params):
        ctx.gcheck = params.url.path == ENDPOINT
        if ctx.gcheck:
            ctx.started = time.monotonic()
            self.record(ctx, "request_started")

    def record(self, ctx, name, **details):
        if not getattr(ctx, "gcheck", False) or len(self.events) >= 24:
            return
        if name == "request_body_chunk_sent" and any(
                e["event"] == name for e in self.events):
            return
        self.events.append({
            "event": name,
            "elapsed_seconds": round(time.monotonic() - ctx.started, 3),
            **details,
        })

    def callback(self, label):
        async def handler(session, ctx, params):
            if label == "response_headers_received":
                self.record(ctx, label, http_status=int(params.response.status))
            else:
                self.record(ctx, label)
        return handler


async def query_once(client, appliance_id, *, sdk_fields=False):
    """Fixed experimental metadata operation on an authenticated owned AC."""
    if type(client) is not NewCloudClient or client._cloud_name != "NetHome Plus":
        raise NewCloudError("read_not_allowed", stage="read_guard")
    if not client._session_id or client._key is None or client._iv is None:
        raise NewCloudError("not_authenticated", stage="request")
    aid = helpers.canonical_id(appliance_id)
    if client._appliances is None or aid not in client._appliances:
        raise NewCloudError("appliance_not_listed", stage="read_guard")
    if client._appliances[aid]["type"] != 0xAC:
        raise NewCloudError("unsupported_appliance", stage="read_guard")
    if getattr(client, "_gcheck_group_list_attempted", False):
        raise NewCloudError("read_not_allowed", stage="read_guard")
    fields = candidate_app2base_fields(aid, key=client._key, iv=client._iv)
    client._gcheck_group_list_attempted = True
    if sdk_fields:
        result = await client._api_request(ENDPOINT, fields, stage="request", sdk_app2base=sdk_fields)
    else:
        result = await client._api_request(ENDPOINT, fields, stage="request")
    if type(result) is not dict:
        raise NewCloudError("invalid_api_result", stage="reply")
    encrypted = result.get("returnData")
    if type(encrypted) is not str or not encrypted:
        raise NewCloudError("missing_reply", stage="reply")
    try:
        model = json.loads(_decrypt_text(encrypted, client._key, client._iv))
    except (ValueError, TypeError, UnicodeError):
        raise NewCloudError("decode_error", stage="envelope") from None
    # The APK may wrap the typed model in a conventional result object.
    if type(model) is dict and "result" in model:
        code = model.get("errCode", model.get("errorCode"))
        if code not in (0, "0"):
            raise NewCloudError("invalid_api_result", stage="reply")
        model = model["result"]
    try:
        return parse_group_list(model)
    except ValueError:
        raise NewCloudError("invalid_api_result", stage="reply") from None


async def run(args):
    report = {
        "experiment": "gcheck_group_list_new",
        "endpoint_candidate": ENDPOINT,
        "form_profile": "sdk_app2base" if args.sdk_fields else "generic",
        "status": "inconclusive",
        "login": "not_run",
        "membership": "not_run",
        "group_list": "not_run",
        "measurement_validation": "not_performed",
        "active_check_started": False,
    }
    client = None
    trace = GroupRequestTrace()
    timeout = args.group_timeout
    report["group_timeout_seconds"] = timeout
    stage = "configuration"
    try:
        creds = helpers.load_ha_credentials(args.ha_config, args.device, "NetHome Plus")
        client = NewCloudClient(creds.account, creds.password,
                                cloud_name="NetHome Plus", region="global", timeout=timeout)
        client._session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=timeout, connect=15, sock_connect=15),
            trust_env=False, trace_configs=[trace.config])
        stage = "login"
        await asyncio.wait_for(client.login(), 50)
        report["login"] = "ok"
        stage = "list_appliances"
        appliances = await asyncio.wait_for(client.list_appliances(), 25)
        aid = helpers.choose_appliance(appliances, creds, args.device)
        report["membership"] = "ok"
        stage = "group_list"
        report["group_list"] = "attempted"
        groups = await asyncio.wait_for(query_once(client, aid, sdk_fields=args.sdk_fields), timeout + 5)
        report["group_list"] = "ok"
        report["group_ids"] = list(groups)
        report["status"] = "completed"
    except Exception as exc:
        report["failure"] = helpers.safe_error(exc, stage)
        if stage == "group_list":
            report["group_list"] = report["failure"]["status"]
    finally:
        if client is not None:
            report["http_requests_attempted"] = client.api_request_count
            report["gcheck_attempted"] = bool(getattr(client, "_gcheck_group_list_attempted", False))
            try:
                await client.close()
            except Exception:
                report["cleanup"] = "failed"
    report["group_http_trace"] = trace.events
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ha-config", default="/config")
    parser.add_argument("--device", default="Jaśminowa")
    parser.add_argument("--group-timeout", type=int, choices=(20, 45, 75), default=20,
                        help="Bounded timeout for the single metadata query")
    parser.add_argument("--sdk-fields", action="store_true",
                        help="Use the audited SDK common field set for this request only")
    parser.add_argument("--run-once", action="store_true",
                        help="Explicitly allow one fresh login and one metadata query")
    args = parser.parse_args()
    if not args.run_once:
        parser.error("Use --run-once to explicitly authorize the experimental request")
    report = asyncio.run(run(args))
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report["status"] == "completed" else 2


if __name__ == "__main__":
    sys.exit(main())
