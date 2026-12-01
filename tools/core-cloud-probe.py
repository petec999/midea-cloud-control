#!/usr/bin/env python3
"""Run one fixed, bounded read-only diagnostic from the Home Assistant Core.

Only ten fixed positional modes are accepted. There are no command, account,
device-ID, host or password arguments. Reports contain decoded measurements
and safe failure categories; authentication stays inside the local process.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import fcntl
import importlib.metadata
import importlib.util
import json
import logging
import os
from pathlib import Path
import signal
import stat
import sys
import time


CONFIG_DIR = Path("/config")
DEVICE_NAME = "Jaśminowa"
MAX_RUNTIME_SECONDS = 50
WORK_SECONDS = 48
CLEANUP_SECONDS = 1
REQUEST_SECONDS = 12
MODES = {
    "baseline_short": (2, ("state_before", "state_middle", "state_after")),
    "baseline_long": (15, ("state_before", "state_middle", "state_after")),
    "group1": (2, ("state_before", "group1", "state_after")),
}
COMPARISON_VARIANTS = {
    "state_lua": "state",
    "group1_compact": "group1",
    "group4_lua": "group4",
    "group4_compact": "group4",
    "appliance_info": "appliance_info",
    "capabilities_lua_first": "capabilities",
    "capabilities_lua_second": "capabilities",
}
MODES.update({variant: (2, ("state_before", variant, "state_after"))
              for variant in COMPARISON_VARIANTS})
AUTH_FAILURE_CODES = frozenset((3101, 3102, 3106, 3144, 3201, 3301, 7610, 65027))
AUTH_FAILURE_HTTP_STATUSES = frozenset((401, 403, 429))
AUTH_FAILURE_STATUSES = frozenset((
    "authentication_error", "not_authenticated", "invalid_session", "missing_session",
))


class ProbeBusy(Exception):
    """Another local diagnostic is already using this worker lock."""


class LibraryUnsupported(Exception):
    """Required library interfaces are absent; no cloud request was attempted."""


class ResponseCapture:
    """Capture exactly one read's response, never a previous request's header."""

    def __init__(self, client):
        self.client = client
        self.response = None

    async def send_read(self, identifier, command):
        self.response = None
        self.response = await self.client.send_read(identifier, command)
        return self.response


def now():
    return datetime.now(timezone.utc).isoformat()


def load_helpers():
    path = Path(__file__).with_name("probe-cloud-new.py")
    spec = importlib.util.spec_from_file_location("_core_cloud_probe_helpers", path)
    if spec is None or spec.loader is None:
        raise LibraryUnsupported
    helpers = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helpers)
    return helpers


def acquire_lock(config_dir):
    # The installer owns this directory. The worker does not create/configure it.
    directory = Path(config_dir) / "midea-diagnostics"
    if directory.is_symlink():
        raise OSError("Unsafe diagnostic directory")
    path = directory / "core-probe.lock"
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise OSError("Invalid diagnostic lock")
        os.fchmod(descriptor, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ProbeBusy from None
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def library_preflight():
    """Check actual Core dependencies before any account is authenticated."""
    from msmart.device.AC import command as ac
    required = ("GetStateCommand", "StateResponse", "GetGroupDataCommand", "Group1Response")
    if any(not isinstance(getattr(ac, name, None), type) for name in required):
        raise LibraryUnsupported
    try:
        for command in (ac.GetStateCommand(), ac.GetGroupDataCommand(1)):
            frame = command.tobytes()
            if not isinstance(frame, bytes) or len(frame) < 13 or frame[9:11] != b"\x03\x41":
                raise LibraryUnsupported
        group = ac.GetGroupDataCommand(1)._group
        if type(group) is not int or group != 1:
            raise LibraryUnsupported
    except Exception:
        raise LibraryUnsupported from None
    versions = {name: importlib.metadata.version(name)
                for name in ("msmart-ng", "aiohttp", "pycryptodome")}
    return ac, versions


def auth_failed(result):
    return (result.get("cloud_error_code") in AUTH_FAILURE_CODES
            or result.get("http_status") in AUTH_FAILURE_HTTP_STATUSES
            or result.get("status") in AUTH_FAILURE_STATUSES)


def finish_report(report):
    first, last = report["results"][0]["status"], report["results"][-1]["status"]
    controls_passed = first == "ok" and last == "ok"
    report["transport_controls"] = {
        "status": "controls_passed" if controls_passed else "inconclusive",
        "initial_state": first, "final_state": last,
    }
    state_rows = [item for item in report["results"] if item["query"] == "state"]
    report["state_reads"] = {
        "planned": len(state_rows),
        "attempted": sum(item.get("attempted", False) for item in state_rows),
        "successful": sum(item["status"] == "ok" for item in state_rows),
    }
    if report["mode"] in COMPARISON_VARIANTS:
        middle = report["results"][1]
        status = middle["status"]
        report["optional_probe"] = {
            "query_variant": report["mode"], "query": middle["query"],
            "status": status,
            "observation": ({"appliance_info": "metadata_received", "capabilities": "capabilities_received"}
                            .get(middle["query"], "decoded") if status == "ok" else "skipped" if
                            status.startswith("skipped") or status == "not_run"
                            else "no_decoded_reply"),
        }
        report["comparison_observation"] = report["optional_probe"]["observation"]
        report["middle_status"] = status
        # A successful pair of controls and a successful optional read are
        # deliberately reported separately, including for a middle Lua C0.
        completed = controls_passed
    elif report["mode"] == "group1":
        status = report["results"][1]["status"]
        report["group1_observation"] = (
            "decoded" if status == "ok" else "skipped" if status.startswith("skipped")
            or status == "not_run" else "no_decoded_reply"
        )
        completed = controls_passed
    else:
        completed = all(item["status"] == "ok" for item in state_rows)
        report["baseline_stability"] = "stable" if completed else "inconclusive"
    report["status"] = "completed" if completed else "inconclusive"
    report["finished_at"] = now()


async def read_group4_once(client, identifier, command, expected, raw_measurements,
                           helpers, stage):
    """Keep only typed group-4 byte fields, with no guessed physical units."""
    started_at = now()
    try:
        response = await asyncio.wait_for(client.send_read(identifier, command), REQUEST_SECONDS)
        if type(response) is not expected:
            result = {"status": "no_reply" if response is None else "unexpected_response", "values": {}}
        else:
            values = raw_measurements(response)
            result = {"status": "ok" if values else "no_decoded_values", "values": values,
                      "response_id": int(response.id), "payload_length": len(response.payload)}
    except Exception as exc:
        result = helpers.safe_error(exc, stage)
    result.update(started_at=started_at, finished_at=now(),
                  measurement_validation="not_performed", units="unverified")
    return result


async def read_metadata_once(client, identifier, command, expected, declarations,
                             helpers, stage, query):
    """Read declarations/metadata without treating them as physical readings."""
    started_at = now()
    try:
        response = await asyncio.wait_for(client.send_read(identifier, command), REQUEST_SECONDS)
        if type(response) is not expected:
            result = {"status": "no_reply" if response is None else "unexpected_response", "values": {}}
        else:
            result = {"status": "ok", "values": {}, "payload_length": response.payload_length}
            if type(response.id) is int:
                result["response_id"] = response.id
            if query == "capabilities":
                result["capabilities"] = declarations(response)
    except Exception as exc:
        result = helpers.safe_error(exc, stage)
    result.update(started_at=started_at, finished_at=now(), data_kind=(
        "appliance_metadata" if query == "appliance_info" else "capability_declarations"))
    return result


async def run(mode, *, config_dir=CONFIG_DIR, client_factory=None, helpers=None):
    if mode not in MODES:
        raise ValueError("Unsupported probe mode")
    started = time.monotonic()
    delay, sequence = MODES[mode]
    report = {
        "schema_version": 1, "kind": "core_cloud_probe", "mode": mode,
        "transport": "cloud_new_cbc", "region": "global", "read_only": True,
        "started_at": now(), "delay_seconds": delay,
        "request_timeout_seconds": REQUEST_SECONDS,
        "maximum_runtime_seconds": MAX_RUNTIME_SECONDS,
        "requested_sequence": list(sequence), "device_reads_attempted": 0,
        "results": [{"step": step, "query": COMPARISON_VARIANTS.get(step, "group1" if step == "group1" else "state"),
                     "status": "not_run", "attempted": False, "values": {}}
                    for step in sequence],
    }
    descriptor = None
    client = None
    stage = "lock"
    active_index = None
    variant_command = None
    raw_measurements = None
    declaration_reader = None
    metadata_response_type = None
    try:
        descriptor = acquire_lock(config_dir)
        stage = "dependencies"
        helpers = load_helpers() if helpers is None else helpers
        ac, report["library_versions"] = library_preflight()
        from cloud_new_transport import response_metadata
        if mode in COMPARISON_VARIANTS:
            from cloud_new_transport import KnownReadCommand, raw_group4_measurements
            variant_command = KnownReadCommand(mode)
            raw_measurements = raw_group4_measurements
            if COMPARISON_VARIANTS[mode] == "group4" and not isinstance(getattr(ac, "Group4Response", None), type):
                raise LibraryUnsupported
            report.update(query_variant=mode, source_shape=variant_command.source_shape,
                          request_length=variant_command.request_length)
            for index, row in enumerate(report["results"]):
                row["query_variant"] = mode if index == 1 else "state_default"
                row["source_shape"] = variant_command.source_shape if index == 1 else "msmart_ng_state"
            middle = report["results"][1]
            if middle["query"] in ("group1", "group4"):
                middle["measurement_validation"] = "not_performed"
            if middle["query"] == "group4":
                middle["units"] = "unverified"
            if middle["query"] in ("appliance_info", "capabilities"):
                from cloud_new_transport import (
                    ApplianceInfoResponse, CapabilitiesDeclarationResponse, capability_declarations,
                )
                metadata_response_type = (ApplianceInfoResponse if middle["query"] == "appliance_info"
                                          else CapabilitiesDeclarationResponse)
                declaration_reader = capability_declarations
                middle["data_kind"] = ("appliance_metadata" if middle["query"] == "appliance_info"
                                       else "capability_declarations")
        if client_factory is None:
            from cloud_new_transport import NewCloudClient
            client_factory = NewCloudClient
        remaining = max(0, WORK_SECONDS - (time.monotonic() - started))
        async with asyncio.timeout(remaining):
            stage = "configuration"
            credentials = helpers.load_ha_credentials(config_dir, DEVICE_NAME)
            report["cloud"] = credentials.cloud
            client = client_factory(credentials.account, credentials.password,
                                    cloud_name=credentials.cloud,
                                    region="global", timeout=REQUEST_SECONDS)
            stage = "login"
            await asyncio.wait_for(client.login(), REQUEST_SECONDS)
            stage = "list_appliances"
            appliances = await asyncio.wait_for(client.list_appliances(), REQUEST_SECONDS)
            stage = "selection"
            identifier = helpers.choose_appliance(appliances, credentials, DEVICE_NAME)

            for index, step in enumerate(sequence):
                active_index = None
                if index:
                    stage = "delay"
                    await asyncio.sleep(delay)
                optional = step == "group1" or step in COMPARISON_VARIANTS
                if optional and report["results"][0]["status"] != "ok":
                    report["results"][index]["status"] = "skipped_initial_control_failed"
                    continue
                stage = step
                active_index = index
                report["device_reads_attempted"] += 1
                report["results"][index]["attempted"] = True
                report["results"][index]["started_at"] = now()
                query = report["results"][index]["query"]
                group = query == "group1"
                command = variant_command if step in COMPARISON_VARIANTS else (
                    ac.GetGroupDataCommand(1) if group else ac.GetStateCommand())
                capture = ResponseCapture(client)
                if query == "group4":
                    result = await read_group4_once(
                        capture, identifier, command, ac.Group4Response, raw_measurements, helpers, step)
                elif query in ("appliance_info", "capabilities"):
                    result = await read_metadata_once(
                        capture, identifier, command, metadata_response_type, declaration_reader, helpers, step, query)
                else:
                    result = await helpers.read_once(
                        capture, identifier, command,
                        ac.Group1Response if group else ac.StateResponse,
                        helpers.GROUP1_FIELDS if group else helpers.STATE_FIELDS,
                        REQUEST_SECONDS, step)
                if result["status"] == "ok":
                    metadata = response_metadata(capture.response)
                    if metadata:
                        result["response_metadata"] = metadata
                report["results"][index].update(result)
                if group:
                    report["results"][index]["measurement_validation"] = "not_performed"
                active_index = None
                if auth_failed(result):
                    report["stop_reason"] = "authentication_or_account_limit"
                    for pending in report["results"][index + 1:]:
                        pending["status"] = "skipped_auth_failure"
                    break
    except ProbeBusy:
        report["stop_reason"] = "already_running"
    except LibraryUnsupported:
        report["failure"] = {"status": "library_unsupported", "stage": "dependencies", "values": {}}
    except TimeoutError:
        # If a single operation timed out outside read_once, retain that stage.
        exhausted = time.monotonic() - started >= WORK_SECONDS - 0.1
        report["stop_reason"] = "total_time_budget" if exhausted else "operation_timeout"
        report["failure"] = {"status": "timeout", "stage": stage, "values": {}}
        if active_index is not None:
            report["results"][active_index].update(status="timeout", finished_at=now())
        for pending in report["results"]:
            if pending["status"] == "not_run":
                pending["status"] = "skipped_time_budget"
    except asyncio.CancelledError:
        report["stop_reason"] = "cancelled"
        if active_index is not None:
            report["results"][active_index].update(status="cancelled", finished_at=now())
    except Exception as exc:
        report["failure"] = (helpers.safe_error(exc, stage) if helpers is not None else
                             {"status": "failed", "stage": stage,
                              "error_type": type(exc).__name__, "values": {}})
    finally:
        if client is not None:
            try:
                await asyncio.wait_for(client.close(), CLEANUP_SECONDS)
            except BaseException as exc:
                report["cleanup"] = {
                    "status": "timeout" if isinstance(exc, TimeoutError) else "failed",
                    "error_type": type(exc).__name__, "values": {},
                }
        if descriptor is not None:
            os.close(descriptor)  # Closing releases flock even after cancellation.
    finish_report(report)
    report["elapsed_seconds"] = round(time.monotonic() - started, 3)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=tuple(MODES))
    args = parser.parse_args(argv)
    logging.disable(logging.CRITICAL)
    # A separate Core process has its own alarm. The cooperative deadline
    # preserves partial JSON; this hard guard also bounds unexpected blocking
    # work and releases the OS lock if the process cannot finish normally.
    previous_handler = signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.setitimer(signal.ITIMER_REAL, MAX_RUNTIME_SECONDS)
    try:
        report = asyncio.run(run(args.mode))
        print(json.dumps(report, ensure_ascii=False, allow_nan=False), flush=True)
        return 0 if report["status"] == "completed" else 2
    except KeyboardInterrupt:
        return 130
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)


if __name__ == "__main__":
    raise SystemExit(main())
