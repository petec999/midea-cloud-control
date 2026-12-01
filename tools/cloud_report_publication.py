#!/usr/bin/env python3
"""Publish an existing sanitized diagnostic through the local Supervisor API.

This module uses only the standard library. It does not read account
credentials, query Midea, run commands, or modify Home Assistant configuration.
It creates/updates one transient diagnostic state so an authenticated HA client
can read the report using the normal state API.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

ENTITY_ID = "sensor.midea_cloud_probe"
ENDPOINT = f"http://supervisor/core/api/states/{ENTITY_ID}"
MAX_REPORT_BYTES = 128 * 1024
REPORT_NAME = re.compile(r"cloud-new-(\d{8}T\d{6}\.\d{6}Z)\.json\Z")
STATE_FIELDS = frozenset((
    "power_on", "operational_mode", "target_temperature", "indoor_temperature",
    "outdoor_temperature", "fan_speed", "swing_mode", "eco", "turbo", "sleep",
    "display_on", "filter_alert", "freeze_protection", "follow_me", "purifier",
    "target_humidity", "aux_heat", "independent_aux_heat", "error_code",
))
GROUP_FIELDS = frozenset((
    "target_compressor_frequency", "compressor_frequency", "compressor_current",
    "compressor_voltage", "indoor_temperature", "outdoor_temperature",
    "indoor_coil_temperature", "outdoor_coil_temperature", "discharge_pipe_temperature",
))
STATUSES = frozenset((
    "ok", "not_run", "no_reply", "no_decoded_values", "skipped_initial_control_failed",
    "failed", "timeout", "cloud_error", "http_error", "authentication_error",
    "empty_api_result", "invalid_api_result", "missing_reply", "invalid_reply",
    "decode_error", "protocol_error", "invalid_command", "not_authenticated",
    "invalid_envelope", "invalid_frame", "configuration_error", "invalid_session",
    "network_error", "missing_session", "response_too_large", "unexpected_response",
    "invalid_json", "missing_login_id", "invalid_appliance_list", "appliance_not_listed",
    "unsupported_appliance", "read_not_allowed", "unsupported_envelope",
))
STAGES = frozenset((
    "login_id", "login", "list_appliances", "appliances", "send", "relay",
    "request", "http", "json", "api", "envelope", "crypto", "protocol",
    "frame", "session", "command", "response", "decrypt", "encrypt",
    "session_keys", "reply", "read_guard", "dependencies", "configuration",
    "selection", "state_before", "group1", "state_after", "cleanup",
))
REASONS = frozenset((
    "ha_config_unreadable", "ha_config_invalid", "ha_config_too_large",
    "ha_entry_missing", "ha_entry_ambiguous", "ha_entry_disabled",
    "ha_credentials_missing", "cloud_mismatch", "unsupported_cloud",
    "invalid_appliance_id", "interactive_terminal_required", "credentials_missing",
    "appliance_not_found", "appliance_ambiguous", "appliance_not_ac", "invalid_appliance_list",
))
ERROR_TYPES = frozenset((
    "ConfigurationError", "NewCloudError", "TimeoutError", "CancelledError",
    "ValueError", "TypeError", "KeyError", "IndexError", "AttributeError",
    "RuntimeError", "OSError", "FileNotFoundError", "PermissionError",
    "ImportError", "ModuleNotFoundError", "PackageNotFoundError",
    "ConnectionError", "ClientError", "ClientConnectionError", "JSONDecodeError",
    "UnicodeDecodeError", "OverflowError", "NotImplementedError", "OtherError",
))
MESSAGES = {
    "invalid_report": "Raport ma nieobsługiwany lub niebezpieczny format; nie został wysłany.",
    "report_missing": "Nie znaleziono zapisanego raportu diagnostyki Midea.",
    "report_unreadable": "Nie można odczytać ostatniego raportu diagnostyki.",
    "unsafe_path": "Ścieżka raportu nie może być dowiązaniem ani plikiem specjalnym.",
    "report_too_large": "Raport przekroczył dozwolony rozmiar; nie został wysłany.",
    "supervisor_token_missing": "Brak SUPERVISOR_TOKEN. Uruchom skrypt w dodatku terminala HA.",
    "ha_http_error": "Home Assistant odrzucił publikację raportu.",
    "ha_unreachable": "Nie udało się połączyć z lokalnym API Home Assistant.",
    "redirect_rejected": "API zwróciło przekierowanie; raport nie został wysłany dalej.",
    "invalid_response": "API nie potwierdziło zapisu raportu diagnostycznego.",
}


class PublicationError(Exception):
    """Fixed safe message, optionally with a numeric HTTP status."""

    def __init__(self, code, *, http_status=None):
        self.code = code if code in MESSAGES else "invalid_report"
        self.http_status = http_status if type(http_status) is int and 100 <= http_status <= 599 else None
        message = MESSAGES[self.code]
        if self.http_status is not None:
            message += f" HTTP {self.http_status}."
        super().__init__(message)


def _require(condition):
    if not condition:
        raise PublicationError("invalid_report")


def _number(value, minimum=-1_000_000_000, maximum=1_000_000_000):
    return type(value) in (int, float) and math.isfinite(value) and minimum <= value <= maximum


def _timestamp(value):
    _require(isinstance(value, str) and re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})", value))
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise PublicationError("invalid_report") from None


def _record(record, fields):
    allowed = {"status", "values", "stage", "transport_stage", "reason", "error_type",
               "cloud_error_code", "http_status", "response_id", "payload_length",
               "started_at", "finished_at", "measurement_validation"}
    _require(isinstance(record, dict) and set(record) <= allowed)
    _require(record.get("status") in STATUSES)
    values = record.get("values")
    _require(isinstance(values, dict) and set(values) <= fields)
    _require(all(v is None or type(v) is bool or _number(v) for v in values.values()))
    for key in ("stage", "transport_stage"):
        if key in record:
            _require(record[key] in STAGES)
    if "reason" in record:
        _require(record["reason"] in REASONS)
    if "error_type" in record:
        # A third-party exception's dynamically chosen class name is not trusted.
        _require(isinstance(record["error_type"], str))
        if record["error_type"] not in ERROR_TYPES:
            record["error_type"] = "OtherError"
    for key in ("cloud_error_code", "http_status", "response_id", "payload_length"):
        if key in record:
            _require(type(record[key]) is int and _number(record[key]))
    for key in ("started_at", "finished_at"):
        if key in record:
            _timestamp(record[key])
    if "measurement_validation" in record:
        _require(record["measurement_validation"] == "not_performed")


def validate_report(report):
    """Return a detached, allowlisted report; reject unrecognized payload fields."""
    try:
        encoded = json.dumps(report, allow_nan=False).encode("utf-8")
        if len(encoded) > MAX_REPORT_BYTES:
            raise PublicationError("report_too_large")
        clean = json.loads(encoded)
        allowed = {"schema_version", "transport", "region", "read_only", "cloud",
                   "delay_seconds", "timeout_seconds", "requested_groups", "request_plan",
                   "device_reads_attempted", "started_at", "finished_at", "state_before",
                   "group1", "state_after", "library_versions", "failure", "cleanup",
                   "status", "transport_health", "group1_observation", "source_revision"}
        _require(isinstance(clean, dict) and set(clean) <= allowed)
        _require(type(clean.get("schema_version")) is int and clean["schema_version"] == 1)
        _require(clean.get("transport") == "cloud_new_cbc" and clean.get("read_only") is True)
        _require(clean.get("region") in ("global", "eu", "us"))
        if "cloud" in clean:
            _require(clean["cloud"] in ("NetHome Plus", "Midea Air"))
        _require(clean.get("requested_groups") == [1])
        _require(clean.get("request_plan") == ["state_before", "group1", "state_after"])
        _require(type(clean.get("device_reads_attempted")) is int and 0 <= clean["device_reads_attempted"] <= 3)
        for key, lower, upper in (("delay_seconds", 2, 60), ("timeout_seconds", 5, 120)):
            _require(_number(clean.get(key), lower, upper))
        for key in ("started_at", "finished_at"):
            _timestamp(clean.get(key))
        for key, fields in (("state_before", STATE_FIELDS), ("state_after", STATE_FIELDS), ("group1", GROUP_FIELDS)):
            _record(clean.get(key), fields)
        for key in ("failure", "cleanup"):
            if key in clean:
                _record(clean[key], frozenset())
        if "library_versions" in clean:
            versions = clean["library_versions"]
            _require(isinstance(versions, dict) and set(versions) <= {"msmart-ng", "aiohttp", "pycryptodome"})
            _require(all(isinstance(v, str) and re.fullmatch(r"\d+(?:\.\d+){1,3}(?:(?:a|b|rc|post|dev)\d+)?", v)
                         for v in versions.values()))
        if "source_revision" in clean:
            _require(isinstance(clean["source_revision"], str) and re.fullmatch(r"[0-9a-f]{40}", clean["source_revision"]))
        initial, final = clean["state_before"]["status"], clean["state_after"]["status"]
        passed = initial == "ok" and final == "ok"
        _require(clean.get("status") == ("completed" if passed else "inconclusive"))
        _require(clean.get("transport_health") == {
            "status": "controls_passed" if passed else "inconclusive",
            "initial_state": initial, "final_state": final,
        })
        group_status = clean["group1"]["status"]
        observation = ("decoded" if group_status == "ok" else "skipped" if group_status in
                       ("not_run", "skipped_initial_control_failed") else "no_decoded_reply")
        _require(clean.get("group1_observation") == observation)
        return clean
    except PublicationError:
        raise
    except Exception:
        raise PublicationError("invalid_report") from None


def load_latest_report(config_dir="/config"):
    """Read the newest named report only; a bad latest file never selects stale data."""
    base = Path(config_dir).resolve()
    directory = base / "midea-diagnostics" / "reports"
    if (base / "midea-diagnostics").is_symlink() or directory.is_symlink():
        raise PublicationError("unsafe_path")
    try:
        names = sorted((p.name for p in directory.iterdir() if REPORT_NAME.fullmatch(p.name)), reverse=True)
    except FileNotFoundError:
        raise PublicationError("report_missing") from None
    except OSError:
        raise PublicationError("report_unreadable") from None
    if not names:
        raise PublicationError("report_missing")
    target = directory / names[0]
    try:
        datetime.strptime(REPORT_NAME.fullmatch(target.name).group(1), "%Y%m%dT%H%M%S.%fZ")
        if target.is_symlink():
            raise PublicationError("unsafe_path")
        descriptor = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise PublicationError("unsafe_path")
            if info.st_size > MAX_REPORT_BYTES:
                raise PublicationError("report_too_large")
            raw = source.read(MAX_REPORT_BYTES + 1)
        if len(raw) > MAX_REPORT_BYTES:
            raise PublicationError("report_too_large")
        return validate_report(json.loads(raw))
    except PublicationError:
        raise
    except (ValueError, UnicodeError):
        raise PublicationError("invalid_report") from None
    except OSError:
        raise PublicationError("report_unreadable") from None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise PublicationError("redirect_rejected")


def publish_report(report):
    """Publish only this diagnostic to the fixed, authenticated local HA endpoint."""
    clean = validate_report(report)
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token or any(c.isspace() for c in token):
        raise PublicationError("supervisor_token_missing")
    payload = {
        "state": clean["status"],
        "attributes": {"friendly_name": "Midea Cloud Probe", "report": clean},
    }
    request = Request(ENDPOINT, data=json.dumps(payload, allow_nan=False).encode("utf-8"), method="POST",
                      headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    # Never send the local authentication header through an environment proxy.
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request, timeout=15) as response:
            if response.status not in (200, 201):
                raise PublicationError("ha_http_error", http_status=response.status)
            raw = response.read(2 * MAX_REPORT_BYTES + 1)
        if len(raw) > 2 * MAX_REPORT_BYTES:
            raise PublicationError("invalid_response")
        result = json.loads(raw)
        if not isinstance(result, dict) or result.get("entity_id") != ENTITY_ID or result.get("state") != clean["status"]:
            raise PublicationError("invalid_response")
        if result.get("attributes", {}).get("report") != clean:
            raise PublicationError("invalid_response")
    except PublicationError:
        raise
    except HTTPError as exc:
        raise PublicationError("ha_http_error", http_status=exc.code) from None
    except (ValueError, UnicodeError, AttributeError):
        raise PublicationError("invalid_response") from None
    except Exception:
        raise PublicationError("ha_unreachable") from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ha-config", default="/config", help="HA configuration directory; read existing report only")
    args = parser.parse_args(argv)
    try:
        report = load_latest_report(args.ha_config)
        publish_report(report)
        print(f"Raport udostępniony w HA: {ENTITY_ID}. Koniec pomiaru: {report['finished_at']}.", file=sys.stderr)
        return 0
    except PublicationError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Publikacja raportu przerwana.", file=sys.stderr)
        return 130
    except Exception:
        print("Publikacja raportu nie powiodła się.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
