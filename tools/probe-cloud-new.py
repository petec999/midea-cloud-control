#!/usr/bin/env python3
"""One read-only C0 -> group 1 -> C0 test through Midea's /new relay.

This diagnostic does not change the installed Home Assistant integration.
Account credentials are read locally from one selected HA config entry or
entered through a real terminal. They never form part of the JSON report.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import getpass
import importlib.metadata
import io
import json
import logging
import math
from pathlib import Path
import sys
import warnings

CLOUDS = ("NetHome Plus", "Midea Air")
STATE_FIELDS = (
    "power_on", "operational_mode", "target_temperature", "indoor_temperature",
    "outdoor_temperature", "fan_speed", "swing_mode", "eco", "turbo", "sleep",
    "display_on", "filter_alert", "freeze_protection", "follow_me", "purifier",
    "target_humidity", "aux_heat", "independent_aux_heat", "error_code",
)
GROUP1_FIELDS = (
    "target_compressor_frequency", "compressor_frequency", "compressor_current",
    "compressor_voltage", "indoor_temperature", "outdoor_temperature",
    "indoor_coil_temperature", "outdoor_coil_temperature", "discharge_pipe_temperature",
)
_SAFE_STATUSES = {
    "failed", "timeout", "cloud_error", "http_error", "authentication_error",
    "empty_api_result", "invalid_api_result", "missing_reply", "invalid_reply",
    "decode_error", "protocol_error", "invalid_command", "not_authenticated",
    "invalid_envelope", "invalid_frame", "configuration_error", "invalid_session",
    "network_error", "missing_session", "response_too_large", "unexpected_response",
    "invalid_json", "missing_login_id", "invalid_appliance_list", "appliance_not_listed",
    "unsupported_appliance", "read_not_allowed", "unsupported_envelope",
}
_SAFE_TRANSPORT_STAGES = {
    "login_id", "login", "list_appliances", "appliances", "send", "relay",
    "request", "http", "json", "api", "envelope", "crypto", "protocol",
    "frame", "session", "command", "response", "decrypt", "encrypt",
    "session_keys", "reply", "read_guard",
}
_CONFIG_CODES = {
    "ha_config_unreadable", "ha_config_invalid", "ha_config_too_large",
    "ha_entry_missing", "ha_entry_ambiguous", "ha_entry_disabled",
    "ha_credentials_missing", "cloud_mismatch", "unsupported_cloud",
    "invalid_appliance_id", "interactive_terminal_required", "credentials_missing",
    "appliance_not_found", "appliance_ambiguous", "appliance_not_ac",
    "invalid_appliance_list",
}


class ConfigurationError(Exception):
    """An actionable code without an account, password, path, or device ID."""

    def __init__(self, code):
        self.code = code if code in _CONFIG_CODES else "ha_config_invalid"
        super().__init__(self.code)


class Credentials:
    """Private in-memory inputs; repr deliberately excludes all values."""

    def __init__(self, account, password, cloud, appliance_id=None):
        self.account = account
        self.password = password
        self.cloud = cloud
        self.appliance_id = appliance_id

    def __repr__(self):
        return "Credentials(<private>)"


def now():
    return datetime.now(timezone.utc).isoformat()


def canonical_id(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ConfigurationError("invalid_appliance_id")
    text = str(value)
    if not text.isascii() or not text.isdecimal():
        raise ConfigurationError("invalid_appliance_id")
    numeric = int(text)
    if not 0 < numeric < 2**64:
        raise ConfigurationError("invalid_appliance_id")
    return str(numeric)


def load_ha_credentials(config_dir, device=None, cloud=None):
    """Read only the integration's selected entry; never modify HA storage."""
    path = Path(config_dir) / ".storage" / "core.config_entries"
    try:
        with path.open("rb") as handle:
            raw = handle.read(20 * 1024 * 1024 + 1)
    except OSError:
        raise ConfigurationError("ha_config_unreadable") from None
    if len(raw) > 20 * 1024 * 1024:
        raise ConfigurationError("ha_config_too_large")
    try:
        document = json.loads(raw)
        entries = document["data"]["entries"]
        if not isinstance(entries, list):
            raise TypeError
    except (ValueError, KeyError, TypeError):
        raise ConfigurationError("ha_config_invalid") from None

    matches = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("domain") != "midea_cloud_control":
            continue
        data = entry.get("data")
        if not isinstance(data, dict):
            continue
        if device is not None and device not in (data.get("appliance_name"), entry.get("title")):
            continue
        matches.append(entry)
    if not matches:
        raise ConfigurationError("ha_entry_missing")
    if len(matches) != 1:
        raise ConfigurationError("ha_entry_ambiguous")
    entry = matches[0]
    if entry.get("disabled_by") is not None:
        raise ConfigurationError("ha_entry_disabled")
    data = entry["data"]
    saved_cloud = data.get("cloud")
    if saved_cloud not in CLOUDS:
        raise ConfigurationError("unsupported_cloud")
    if cloud is not None and cloud != saved_cloud:
        raise ConfigurationError("cloud_mismatch")
    account, password = data.get("username"), data.get("password")
    if not isinstance(account, str) or not account.strip() or not isinstance(password, str) or not password:
        raise ConfigurationError("ha_credentials_missing")
    appliance_id = canonical_id(data.get("appliance_id"))
    return Credentials(account.strip(), password, saved_cloud, appliance_id)


def prompt_credentials(cloud=None):
    """Refuse getpass's visible-input fallback, even with redirected stdin."""
    try:
        terminal = io.TextIOWrapper(io.FileIO("/dev/tty", "r+"),
                                    encoding="utf-8", write_through=True)
    except OSError:
        raise ConfigurationError("interactive_terminal_required") from None
    try:
        with terminal:
            terminal.write("App account email: ")
            account = terminal.readline().strip()
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                password = getpass.getpass("App password: ", stream=terminal)
    except (OSError, EOFError, getpass.GetPassWarning):
        raise ConfigurationError("interactive_terminal_required") from None
    if not account or not password:
        raise ConfigurationError("credentials_missing")
    return Credentials(account, password, cloud or CLOUDS[0])


def choose_appliance(appliances, credentials, device=None):
    """Require exact membership in the authenticated account and AC type."""
    if not isinstance(appliances, dict):
        raise ConfigurationError("invalid_appliance_list")
    candidates = {}
    for key, info in appliances.items():
        if not isinstance(info, dict):
            raise ConfigurationError("invalid_appliance_list")
        identifier = canonical_id(key)
        if identifier in candidates:
            raise ConfigurationError("invalid_appliance_list")
        candidates[identifier] = info
    if credentials.appliance_id is not None:
        identifier = credentials.appliance_id
        if identifier not in candidates:
            raise ConfigurationError("appliance_not_found")
    else:
        matches = [identifier for identifier, info in candidates.items()
                   if (device is not None and info.get("name") == device)
                   or (device is None and info.get("type") == 0xAC)]
        if not matches:
            raise ConfigurationError("appliance_not_found")
        if len(matches) != 1:
            raise ConfigurationError("appliance_ambiguous")
        identifier = matches[0]
    if candidates[identifier].get("type") != 0xAC:
        raise ConfigurationError("appliance_not_ac")
    return identifier


def safe_error(exc, stage):
    """No exception messages, response bodies, or arbitrary detail strings."""
    result = {"status": "timeout" if isinstance(exc, TimeoutError) else "failed",
              "stage": stage, "error_type": type(exc).__name__}
    if isinstance(exc, ConfigurationError):
        result.update(status="configuration_error", reason=exc.code)
    details = getattr(exc, "details", {})
    if isinstance(details, dict):
        status, transport_stage = details.get("status"), details.get("stage")
        if isinstance(status, str) and status in _SAFE_STATUSES:
            result["status"] = status
        if isinstance(transport_stage, str) and transport_stage in _SAFE_TRANSPORT_STAGES:
            result["transport_stage"] = transport_stage
        for key in ("cloud_error_code", "http_status"):
            value = details.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                result[key] = value
    result["values"] = {}
    return result


def numeric_values(response, fields):
    result = {}
    for field in fields:
        try:
            value = getattr(response, field, None)
        except Exception:
            value = None
        if isinstance(value, bool) or isinstance(value, int):
            result[field] = value
        elif isinstance(value, float) and math.isfinite(value):
            result[field] = value
        else:
            result[field] = None
    return result


async def read_once(client, identifier, command, expected, fields, timeout, stage):
    started_at = now()
    try:
        response = await asyncio.wait_for(client.send_read(identifier, command), timeout)
        if not isinstance(response, expected):
            result = {"status": "no_reply" if response is None else "unexpected_response",
                      "values": {}}
        else:
            values = numeric_values(response, fields)
            result = {"status": "ok" if any(value is not None for value in values.values())
                      else "no_decoded_values", "values": values,
                      "response_id": int(response.id), "payload_length": len(response.payload)}
    except Exception as exc:
        result = safe_error(exc, stage)
    result.update(started_at=started_at, finished_at=now())
    return result


async def run(args, *, client_factory=None):
    report = {
        "schema_version": 1,
        "transport": "cloud_new_cbc",
        "region": "global" if args.region == "default" else args.region,
        "read_only": True,
        "delay_seconds": args.delay,
        "timeout_seconds": args.timeout,
        "requested_groups": [1],
        "request_plan": ["state_before", "group1", "state_after"],
        "device_reads_attempted": 0,
        "started_at": now(),
        "state_before": {"status": "not_run", "values": {}},
        "group1": {"status": "not_run", "values": {}},
        "state_after": {"status": "not_run", "values": {}},
    }
    client = None
    stage = "dependencies"
    try:
        from msmart.device.AC import command as ac
        if client_factory is None:
            from cloud_new_transport import NewCloudClient
            client_factory = NewCloudClient
        report["library_versions"] = {
            name: importlib.metadata.version(name)
            for name in ("msmart-ng", "aiohttp", "pycryptodome")
        }
        stage = "configuration"
        credentials = (load_ha_credentials(args.ha_config, args.device, args.cloud)
                       if args.ha_config is not None else prompt_credentials(args.cloud))
        report["cloud"] = credentials.cloud
        client = client_factory(credentials.account, credentials.password,
                                cloud_name=credentials.cloud,
                                region=args.region, timeout=args.timeout)
        stage = "login"
        print("Logging in to the selected cloud region...", file=sys.stderr, flush=True)
        await asyncio.wait_for(client.login(), args.timeout)
        stage = "list_appliances"
        appliances = await asyncio.wait_for(client.list_appliances(), args.timeout)
        stage = "selection"
        identifier = choose_appliance(appliances, credentials, args.device)
        stage = "state_before"
        print("Reading initial basic state...", file=sys.stderr, flush=True)
        report["device_reads_attempted"] += 1
        report["state_before"] = await read_once(
            client, identifier, ac.GetStateCommand(), ac.StateResponse,
            STATE_FIELDS, args.timeout, stage)

        if report["state_before"]["status"] == "ok":
            await asyncio.sleep(args.delay)
            stage = "group1"
            print("Reading group 1 once...", file=sys.stderr, flush=True)
            report["device_reads_attempted"] += 1
            report["group1"] = await read_once(
                client, identifier, ac.GetGroupDataCommand(1), ac.Group1Response,
                GROUP1_FIELDS, args.timeout, stage)
            report["group1"]["measurement_validation"] = "not_performed"
        else:
            report["group1"] = {"status": "skipped_initial_control_failed", "values": {}}
        await asyncio.sleep(args.delay)
        stage = "state_after"
        print("Reading final basic state...", file=sys.stderr, flush=True)
        report["device_reads_attempted"] += 1
        report["state_after"] = await read_once(
            client, identifier, ac.GetStateCommand(), ac.StateResponse,
            STATE_FIELDS, args.timeout, stage)
    except Exception as exc:
        report["failure"] = safe_error(exc, stage)
    finally:
        if client is not None:
            try:
                await client.close()
            except Exception as exc:
                report["cleanup"] = safe_error(exc, "cleanup")

    initial = report["state_before"]["status"]
    final = report["state_after"]["status"]
    controls_passed = initial == "ok" and final == "ok"
    report["status"] = "completed" if controls_passed else "inconclusive"
    report["transport_health"] = {
        "status": "controls_passed" if controls_passed else "inconclusive",
        "initial_state": initial,
        "final_state": final,
    }
    report["group1_observation"] = (
        "decoded" if report["group1"]["status"] == "ok"
        else "skipped" if report["group1"]["status"] in
        ("not_run", "skipped_initial_control_failed") else "no_decoded_reply")
    report["finished_at"] = now()
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if controls_passed else 2


def make_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ha-config", type=Path,
                        help="Read the selected Midea Cloud Control entry from this HA config directory")
    parser.add_argument("--device", help="Exact appliance name (or HA entry title), with no partial matching")
    parser.add_argument("--cloud", choices=CLOUDS,
                        help="Cloud used by the account; in HA mode must match the saved entry")
    parser.add_argument("--region", choices=("eu", "global", "us", "default"), default="global",
                        help="One regional endpoint only; default is global, with no automatic fallback")
    parser.add_argument("--delay", type=float, default=15,
                        help="Seconds between device requests (2-60; default 15)")
    parser.add_argument("--timeout", type=float, default=20,
                        help="Timeout per operation in seconds (5-120; default 20)")
    return parser


def main(argv=None):
    parser = make_parser()
    args = parser.parse_args(argv)
    if not 2 <= args.delay <= 60 or not 5 <= args.timeout <= 120:
        parser.error("delay must be 2-60 s and timeout must be 5-120 s")
    logging.disable(logging.CRITICAL)
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
