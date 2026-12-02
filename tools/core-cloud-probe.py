#!/usr/bin/env python3
"""Run one fixed, bounded read-only diagnostic from the Home Assistant Core.

Only fixed positional modes are accepted. There are no command, account,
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
LAN_REQUEST_SECONDS = 5
DISCOVERY_SECONDS = 3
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
    "state_uart": "state",
    "group1_homekit": "group1",
    "group4_uart": "group4",
    "group4_iobroker": "group4",
    "group4_nodered": "group4",
    "capabilities_nodered": "capabilities",
}
DIAGNOSTIC_VARIANTS = {
    "group0_compact": "group0", "group3_compact": "group3",
    "humidity_b1": "humidity", "louver_vertical_b1": "louver_vertical",
}
COMPARISON_VARIANTS.update(DIAGNOSTIC_VARIANTS)
RELAY_VARIANTS = {
    "state_full_relay": "state", "group1_full_relay": "group1",
    "state_wait_relay": "state", "group1_wait_relay": "group1",
}
COMPARISON_VARIANTS.update(RELAY_VARIANTS)
LAN_VARIANTS = {
    "lan_discovery": "discovery", "lan_state": "state", "lan_group1": "group1",
    "lan_group1_compact": "group1", "lan_group4_lua": "group4", "lan_group4_compact": "group4",
}
COMPARISON_VARIANTS.update(LAN_VARIANTS)
MODES.update({variant: (2, ("state_before", variant, "state_after"))
              for variant in COMPARISON_VARIANTS})
AUTH_FAILURE_CODES = frozenset((3101, 3102, 3106, 3144, 3201, 3301, 7610, 65027))
AUTH_FAILURE_HTTP_STATUSES = frozenset((401, 403, 429))
AUTH_FAILURE_STATUSES = frozenset((
    "authentication_error", "not_authenticated", "invalid_session", "missing_session",
))
LAN_FAILURE_STATUSES = frozenset((
    "discovery_timeout", "discovery_ambiguous", "invalid_discovery", "missing_lan_credentials",
    "lan_authentication_failed", "no_reply", "unexpected_response", "read_not_allowed",
    "appliance_not_listed", "invalid_frame", "timeout", "network_error",
    "client_closed",
))
LAN_FAILURE_STAGES = frozenset(("discovery", "authentication", "request", "protocol", "cleanup", "read_guard"))


class ProbeBusy(Exception):
    """Another local diagnostic is already using this worker lock."""


class LibraryUnsupported(Exception):
    """Required library interfaces are absent; no cloud request was attempted."""


class LanSetupFailed(Exception):
    def __init__(self, status, stage):
        self.details = {"status": status, "stage": stage}
        super().__init__(status)


class ResponseCapture:
    """Capture exactly one read's response, never a previous request's header."""

    def __init__(self, client):
        self.client = client
        self.response = None
        self.error = None

    async def send_read(self, identifier, command):
        self.response = None
        self.error = None
        try:
            self.response = await self.client.send_read(identifier, command)
        except BaseException as exc:
            self.error = exc
            raise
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
            or result.get("status") in AUTH_FAILURE_STATUSES
            or result.get("status") in ("missing_lan_credentials", "lan_authentication_failed", "client_closed"))


def copy_discovery_channels(source, destination):
    # Only public, fixed listener labels; no dynamic ports, IPs or packet data.
    for key, allowed, kind in (
        ("fixed_receive_ports_open", (7083, 15000), int),
        ("matching_receive_channels", ("ephemeral", "7083", "15000"), str),
    ):
        values = source.get(key)
        if (type(values) is list and len(values) <= len(allowed)
                and all(type(value) is kind and value in allowed for value in values)
                and len(set(values)) == len(values)):
            destination[key] = sorted(values)


def safe_lan_error(exc, stage, helpers):
    result = helpers.safe_error(exc, stage)
    details = getattr(exc, "details", {})
    if isinstance(details, dict):
        if details.get("status") in LAN_FAILURE_STATUSES:
            result["status"] = details["status"]
        if details.get("stage") in LAN_FAILURE_STAGES:
            result["transport_stage"] = details["stage"]
        count = details.get("udp_datagrams_sent")
        if type(count) is int and 0 <= count <= 2:
            result["udp_datagrams_sent"] = count
        copy_discovery_channels(details, result)
    return result


def safe_discovery_summary(discovered):
    data = discovered.safe_summary()
    result = {"status": "discovered"}
    for key in ("lan_version", "device_type", "udp_datagrams_sent", "matching_responses"):
        value = data.get(key)
        if type(value) is int and 0 <= value <= 65535:
            result[key] = value
    mismatch = data.get("advertised_ip_mismatch")
    if type(mismatch) is bool:
        result["advertised_ip_mismatch"] = mismatch
    conflict = data.get("model_metadata_conflict")
    model_code, subtype = data.get("protocol_model_code"), data.get("protocol_subtype")
    result["model_metadata_conflict"] = conflict if type(conflict) is bool else None
    result["protocol_model_code"] = (
        model_code if conflict is False and type(model_code) is str and len(model_code) == 8
        and model_code.isascii() and model_code.isalnum() else None)
    result["protocol_subtype"] = (
        subtype if conflict is False and type(subtype) is int and 0 <= subtype <= 65535 else None)
    # Retain only the fixed, non-identifying classifications from discovery.
    # Do not let a raw 16-byte factory identifier enter the HA report.
    relation = data.get("v3_trailer_relation")
    if type(relation) is str and relation in (
            "all_zero", "derived_little", "derived_big", "derived_both",
            "different", "mixed_observations"):
        result["v3_trailer_relation"] = relation
    transport_conflict = data.get("transport_metadata_conflict")
    if type(transport_conflict) is bool:
        result["transport_metadata_conflict"] = transport_conflict
        if not transport_conflict:
            for key in ("udp_discovery_version", "appliance_protocol_code"):
                value = data.get(key)
                if type(value) is int and 0 <= value <= 255:
                    result[key] = value
            label = data.get("advertised_protocol_version")
            if (type(label) is str and len(label) == 12 and label.isascii()
                    and label.isdecimal() and label != "000000000000"):
                result["advertised_protocol_version"] = label
    connection_conflict = data.get("connection_metadata_conflict")
    if type(connection_conflict) is bool:
        result["connection_metadata_conflict"] = connection_conflict
        if not connection_conflict:
            server = data.get("advertised_server_connected")
            if type(server) is bool:
                result["advertised_server_connected"] = server
            maximum = data.get("advertised_max_tcp_count")
            active = data.get("advertised_current_tcp_count")
            if (type(maximum) is int and type(active) is int
                    and 1 <= maximum <= 255 and 0 <= active <= maximum):
                result["advertised_max_tcp_count"] = maximum
                result["advertised_current_tcp_count"] = active
    copy_discovery_channels(data, result)
    return result


def lan_read_count(client):
    """Count allowed transport attempts, including timeouts but not preflight refusals."""
    try:
        value = client.safe_summary().get("read_attempts")
    except Exception:
        return None
    return value if type(value) is int and value >= 0 else None


async def close_clients(clients):
    results = await asyncio.gather(*(client.close() for client in clients), return_exceptions=True)
    errors = [type(result).__name__ for result in results if isinstance(result, BaseException)]
    return errors


def finish_report(report):
    first, last = report["results"][0]["status"], report["results"][-1]["status"]
    controls_passed = first == "ok" and last == "ok"
    report["transport_controls"] = {
        "status": "controls_passed" if controls_passed else "inconclusive",
        "initial_state": first, "final_state": last,
    }
    if report["mode"] in LAN_VARIANTS:
        report["transport_controls"]["transport"] = "cloud_new_cbc" if report["mode"] == "lan_discovery" else "lan"
        report["transport_controls"]["validates_lan_reads"] = report["mode"] != "lan_discovery" and controls_passed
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
            "observation": ({"appliance_info": "metadata_received", "capabilities": "capabilities_received",
                             "discovery": "device_discovered"}
                            .get(middle["query"], "decoded") if status == "ok" else "skipped" if
                            status.startswith("skipped") or status == "not_run"
                            else "no_decoded_reply"),
        }
        if middle.get("observation") in ("received", "missing", "device_status", "invalid_value"):
            report["optional_probe"]["observation"] = middle["observation"]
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
                           helpers, stage, timeout=REQUEST_SECONDS):
    """Keep only typed group-4 byte fields, with no guessed physical units."""
    started_at = now()
    try:
        response = await asyncio.wait_for(client.send_read(identifier, command), timeout)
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


async def read_diagnostic_once(client, identifier, command, expected, decode_values,
                               helpers, stage):
    """Keep a valid reply distinct from a missing/invalid physical value."""
    started_at = now()
    try:
        response = await asyncio.wait_for(client.send_read(identifier, command), REQUEST_SECONDS)
        if type(response) is not expected or response.query_variant != command.variant:
            result = {"status": "no_reply" if response is None else "unexpected_response", "values": {}}
        else:
            details = decode_values(response)
            status = {"received": "ok", "missing": "no_decoded_values",
                      "device_status": "device_status", "invalid_value": "invalid_value"}[details["observation"]]
            result = dict(details, status=status, response_id=int(response.id),
                          payload_length=len(response.payload))
    except Exception as exc:
        result = helpers.safe_error(exc, stage)
    result.update(started_at=started_at, finished_at=now(),
                  measurement_validation="not_performed", units_verified=False)
    return result


async def run(mode, *, config_dir=CONFIG_DIR, client_factory=None, helpers=None,
              discoverer=None, lan_client_factory=None):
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
    lan_mode = mode in LAN_VARIANTS
    lan_reads = lan_mode and mode != "lan_discovery"
    if lan_mode:
        report["transport"] = "lan" if lan_reads else "cloud_controls_with_udp_discovery"
        report["query_variant"] = mode
        report["request_counts"] = {
            "cloud_api_requests": None, "lan_credential_api_requests": 0,
            "udp_discovery_datagrams_sent": 0, "udp_matching_responses": 0,
            "cloud_ac_queries": 0, "lan_ac_queries": 0, "lan_authentication_attempts": 0,
        }
        report["request_timeout_seconds"] = LAN_REQUEST_SECONDS if lan_reads else REQUEST_SECONDS
        report["cloud_setup_timeout_seconds"] = REQUEST_SECONDS
        for row in report["results"]:
            row["transport"] = "udp_discovery" if row["query"] == "discovery" else "lan" if lan_reads else "cloud_new_cbc"
    descriptor = None
    client = None
    lan_client = None
    stage = "lock"
    active_index = None
    variant_command = None
    raw_measurements = None
    declaration_reader = None
    metadata_response_type = None
    diagnostic_response_type = None
    diagnostic_reader = None
    try:
        descriptor = acquire_lock(config_dir)
        stage = "dependencies"
        helpers = load_helpers() if helpers is None else helpers
        ac, report["library_versions"] = library_preflight()
        from cloud_new_transport import response_metadata
        if lan_mode:
            if discoverer is None or lan_client_factory is None:
                from lan_read_transport import discover_appliance, LanReadClient
                discoverer = discover_appliance if discoverer is None else discoverer
                lan_client_factory = LanReadClient if lan_client_factory is None else lan_client_factory
        if mode in COMPARISON_VARIANTS:
            from cloud_new_transport import KnownReadCommand, RelayReadCommand, raw_group4_measurements
            if mode in RELAY_VARIANTS:
                variant_command = RelayReadCommand(mode)
                shape, request_length = variant_command.source_shape, variant_command.request_length
            elif mode == "lan_discovery":
                variant_command = None
                shape, request_length = "udp_discovery_fixed_ports", None
            elif mode in ("lan_state", "lan_group1"):
                variant_command = ac.GetStateCommand() if mode == "lan_state" else ac.GetGroupDataCommand(1)
                shape = "msmart_ng_state" if mode == "lan_state" else "msmart_ng_group1"
                request_length = len(variant_command.tobytes())
            else:
                variant_command = KnownReadCommand(mode[4:] if lan_mode else mode)
                shape, request_length = variant_command.source_shape, variant_command.request_length
            raw_measurements = raw_group4_measurements
            if COMPARISON_VARIANTS[mode] == "group4" and not isinstance(getattr(ac, "Group4Response", None), type):
                raise LibraryUnsupported
            report.update(query_variant=mode, source_shape=shape)
            if request_length is not None:
                report["request_length"] = request_length
            for index, row in enumerate(report["results"]):
                row["query_variant"] = mode if index == 1 else "state_default"
                row["source_shape"] = shape if index == 1 else "msmart_ng_state"
            middle = report["results"][1]
            if middle["query"] in ("group1", "group4"):
                middle["measurement_validation"] = "not_performed"
            if middle["query"] == "group4":
                middle["units"] = "unverified"
            if middle["query"] == "discovery":
                middle["data_kind"] = "discovery"
            if mode in DIAGNOSTIC_VARIANTS:
                from cloud_new_transport import DiagnosticReadResponse, diagnostic_read_values
                diagnostic_response_type = DiagnosticReadResponse
                diagnostic_reader = diagnostic_read_values
                middle.update(measurement_validation="not_performed", units_verified=False)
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

            async def discover_selected():
                try:
                    options = {"listen_fixed_ports": True} if mode == "lan_discovery" else {}
                    found = await asyncio.wait_for(
                        discoverer(identifier, timeout=DISCOVERY_SECONDS, **options),
                        DISCOVERY_SECONDS + 0.5)
                except BaseException as exc:
                    details = getattr(exc, "details", {})
                    count = details.get("udp_datagrams_sent") if isinstance(details, dict) else None
                    report["request_counts"]["udp_discovery_datagrams_sent"] = count if type(count) is int and 0 <= count <= 2 else None
                    report["request_counts"]["udp_matching_responses"] = None
                    raise
                summary = safe_discovery_summary(found)
                if found.version not in (2, 3):
                    raise LanSetupFailed("invalid_discovery", "discovery")
                report["lan_discovery"] = summary
                report["request_counts"]["udp_discovery_datagrams_sent"] = summary.get("udp_datagrams_sent")
                report["request_counts"]["udp_matching_responses"] = summary.get("matching_responses")
                return found

            if lan_mode:
                model_number = appliances[identifier].get("model_number")
                report["device_model_number"] = model_number if type(model_number) is int else None
            if lan_reads:
                stage = "lan_discovery"
                discovered = await discover_selected()
                lan_credentials = None
                if discovered.version == 3:
                    stage = "lan_credentials"
                    pairs = await asyncio.wait_for(client.get_lan_credentials(identifier), REQUEST_SECONDS)
                    if not pairs:
                        raise LanSetupFailed("missing_lan_credentials", "authentication")
                    # The cloud helper stops at the first confirmed matching
                    # pair. Authentication is attempted once, without fallback.
                    lan_credentials = pairs[0]
                stage = "lan_authentication"
                lan_client = lan_client_factory(discovered, credentials=lan_credentials, timeout=LAN_REQUEST_SECONDS)
                await asyncio.wait_for(lan_client.authenticate(), LAN_REQUEST_SECONDS)
            read_client = lan_client if lan_reads else client
            read_timeout = LAN_REQUEST_SECONDS if lan_reads else REQUEST_SECONDS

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
                report["results"][index]["attempted"] = True
                report["results"][index]["started_at"] = now()
                query = report["results"][index]["query"]
                if query == "discovery":
                    try:
                        await discover_selected()
                        report["results"][index].update(
                            status="ok", data_kind="discovery", discovery=report["lan_discovery"], finished_at=now())
                    except Exception as exc:
                        failure = safe_lan_error(exc, "lan_discovery", helpers)
                        report["results"][index].update(failure, finished_at=now())
                        if auth_failed(failure):
                            report["stop_reason"] = "authentication_or_account_limit"
                            for pending in report["results"][index + 1:]:
                                pending["status"] = "skipped_auth_failure"
                            break
                        # Negative UDP discovery still gets its final cloud C0
                        # control. It never authenticates or reads a LAN device.
                    active_index = None
                    continue
                report["device_reads_attempted"] += 1
                if lan_mode:
                    report["request_counts"]["lan_ac_queries" if lan_reads else "cloud_ac_queries"] += 1
                group = query == "group1"
                command = variant_command if step in COMPARISON_VARIANTS else (
                    ac.GetGroupDataCommand(1) if group else ac.GetStateCommand())
                previous_lan_reads = lan_read_count(lan_client) if lan_reads else None
                capture = ResponseCapture(read_client)
                if query == "group4":
                    result = await read_group4_once(
                        capture, identifier, command, ac.Group4Response, raw_measurements, helpers, step, read_timeout)
                elif query in ("appliance_info", "capabilities"):
                    result = await read_metadata_once(
                        capture, identifier, command, metadata_response_type, declaration_reader, helpers, step, query)
                elif step in DIAGNOSTIC_VARIANTS:
                    result = await read_diagnostic_once(
                        capture, identifier, command, diagnostic_response_type, diagnostic_reader, helpers, step)
                else:
                    result = await helpers.read_once(
                        capture, identifier, command,
                        ac.Group1Response if group else ac.StateResponse,
                        helpers.GROUP1_FIELDS if group else helpers.STATE_FIELDS,
                        read_timeout, step)
                if lan_reads and capture.error is not None:
                    result.update(safe_lan_error(capture.error, step, helpers))
                if lan_reads and previous_lan_reads is not None:
                    current_lan_reads = lan_read_count(lan_client)
                    if current_lan_reads == previous_lan_reads:
                        # A lost V3 session is rejected before a second handshake
                        # or AC request. Do not count it as a failed C0 reply.
                        report["results"][index]["attempted"] = False
                        report["device_reads_attempted"] -= 1
                if result["status"] == "ok" or result.get("observation") in (
                        "missing", "device_status", "invalid_value"):
                    metadata = response_metadata(capture.response)
                    if metadata:
                        result["response_metadata"] = metadata
                report["results"][index].update(result)
                if group:
                    report["results"][index]["measurement_validation"] = "not_performed"
                active_index = None
                if auth_failed(result):
                    report["stop_reason"] = "lan_session_unavailable" if lan_reads else "authentication_or_account_limit"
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
        report["failure"] = (safe_lan_error(exc, stage, helpers) if lan_mode and helpers is not None else
                             helpers.safe_error(exc, stage) if helpers is not None else
                             {"status": "failed", "stage": stage,
                              "error_type": type(exc).__name__, "values": {}})
        if lan_mode and stage in ("configuration", "login", "list_appliances", "selection",
                                  "lan_discovery", "lan_credentials", "lan_authentication"):
            report["stop_reason"] = "lan_setup_failed"
            for pending in report["results"]:
                if pending["status"] == "not_run":
                    pending["status"] = "skipped_lan_setup_failure"
    finally:
        if lan_mode and client is not None:
            for attribute, key in (("api_request_count", "cloud_api_requests"),
                                   ("lan_credential_request_count", "lan_credential_api_requests")):
                count = getattr(client, attribute, None)
                report["request_counts"][key] = count if type(count) is int and count >= 0 else None
        if lan_client is not None:
            try:
                summary = lan_client.safe_summary()
            except Exception:
                summary = {}
            for attribute, key in (("authentication_attempts", "lan_authentication_attempts"),
                                   ("read_attempts", "lan_ac_queries")):
                count = summary.get(attribute)
                report["request_counts"][key] = count if type(count) is int and count >= 0 else None
        clients = [item for item in (lan_client, client) if item is not None]
        if clients:
            try:
                errors = await asyncio.wait_for(close_clients(clients), CLEANUP_SECONDS)
                if errors:
                    report["cleanup"] = {"status": "failed", "error_types": errors, "values": {}}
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
