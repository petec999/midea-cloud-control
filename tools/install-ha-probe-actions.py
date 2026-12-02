#!/usr/bin/env python3
"""Install four bounded, read-only Midea diagnostic actions in Home Assistant.

Run once in the Advanced SSH & Web Terminal app. This installer never runs a
Midea test. It preserves existing YAML text, checks the configuration, reloads
shell_command and verifies all existing commands plus the diagnostic commands.
Only explicitly recognized YAML layouts are edited; ambiguous layouts stop
before any configuration is written.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


REPOSITORY = "petec999/midea-cloud-control"
LEGACY_SOURCE_FILES = ("core-cloud-probe.py", "cloud_new_transport.py", "probe-cloud-new.py")
SOURCE_FILES = LEGACY_SOURCE_FILES + ("lan_read_transport.py",)
MODES = ("baseline_short", "baseline_long", "group1")
LEGACY_COMMANDS = tuple(f"midea_cloud_probe_{mode}" for mode in MODES)
COMPARE_NAME = "midea_cloud_probe_compare"
PR7_COMPARE_VARIANTS = ("state_lua", "group1_compact", "group4_lua", "group4_compact")
PR8_COMPARE_VARIANTS = PR7_COMPARE_VARIANTS + (
    "appliance_info", "capabilities_lua_first", "capabilities_lua_second",
)
PR9_COMPARE_VARIANTS = PR8_COMPARE_VARIANTS + (
    "lan_discovery", "lan_state", "lan_group1", "lan_group1_compact",
    "lan_group4_lua", "lan_group4_compact",
)
PR11_COMPARE_VARIANTS = PR9_COMPARE_VARIANTS + (
    "state_uart", "group1_homekit", "group4_uart", "group4_iobroker",
    "group4_nodered", "capabilities_nodered",
)
SCHEMA6_COMPARE_VARIANTS = PR11_COMPARE_VARIANTS + (
    "group0_compact", "group3_compact", "humidity_b1", "louver_vertical_b1",
)
COMPARE_VARIANTS = SCHEMA6_COMPARE_VARIANTS + (
    "state_full_relay", "group1_full_relay", "state_wait_relay", "group1_wait_relay",
)
COMMANDS = LEGACY_COMMANDS + (COMPARE_NAME,)
CORE_SCRIPT = "/config/midea-diagnostics/core-actions/core-cloud-probe.py"
# Only fixed literals are emitted. Never put the supplied `variant` itself in
# the command text: an unknown/missing value must fail the worker CLI whitelist.
def compare_argument(variants):
    return ''.join(
        "{% " + ("if" if index == 0 else "elif") + " variant | default('') == '" + value + "' %}" + value
        for index, value in enumerate(variants)
    ) + "{% else %}invalid_variant{% endif %}"


COMPARE_ARGUMENT = compare_argument(COMPARE_VARIANTS)
PR7_COMPARE_ARGUMENT = compare_argument(PR7_COMPARE_VARIANTS)
PR8_COMPARE_ARGUMENT = compare_argument(PR8_COMPARE_VARIANTS)
PR9_COMPARE_ARGUMENT = compare_argument(PR9_COMPARE_VARIANTS)
PR11_COMPARE_ARGUMENT = compare_argument(PR11_COMPARE_VARIANTS)
SCHEMA6_COMPARE_ARGUMENT = compare_argument(SCHEMA6_COMPARE_VARIANTS)
BEGIN = "# BEGIN MIDEA CLOUD PROBE ACTIONS (managed)"
END = "# END MIDEA CLOUD PROBE ACTIONS (managed)"
OWNER = "midea-cloud-control/ha-probe-actions/v1"
MANIFEST = "install-manifest.json"
MAX_SOURCE = 256 * 1024
MAX_CONFIG = 2 * 1024 * 1024
MAX_API_RESPONSE = 4 * 1024 * 1024
MESSAGES = {
    "invalid_revision": "Wymagany jest pełny 40-znakowy identyfikator wersji Git.",
    "config_missing": "Nie znaleziono configuration.yaml. Uruchom instalator w terminalu HA.",
    "unsafe_path": "Ścieżka instalacji jest dowiązaniem, plikiem specjalnym lub wychodzi poza katalog HA.",
    "config_unreadable": "Nie można odczytać lokalnej konfiguracji HA.",
    "config_layout": "Nieobsługiwany lub niejednoznaczny zapis YAML. Obsługiwane: shell_command jako blok, !include plik lub !include_dir_merge_named katalog. Niczego nie nadpisano.",
    "command_conflict": "Nazwa akcji diagnostycznej jest już używana poza zarządzanym blokiem. Niczego nie nadpisano.",
    "managed_changed": "Zarządzane pliki lub blok YAML zmieniono lokalnie. Instalator nie nadpisze tych zmian.",
    "busy": "Inna instalacja lub próba diagnostyczna trwa. Poczekaj na jej zakończenie.",
    "source_download": "Nie udało się pobrać i sprawdzić przypiętej wersji skryptów.",
    "token_missing": "Brak SUPERVISOR_TOKEN. Uruchom instalator w dodatku terminala Home Assistant.",
    "api_error": "Lokalne API Supervisor/Home Assistant odrzuciło operację.",
    "api_unreachable": "Nie udało się połączyć z lokalnym API Supervisor/Home Assistant.",
    "api_response": "Lokalne API zwróciło nieprawidłową odpowiedź.",
    "redirect_rejected": "Lokalne API zwróciło przekierowanie; token nie został przekazany dalej.",
    "check_failed": "Sprawdzenie konfiguracji HA nie powiodło się.",
    "verify_failed": "Nie potwierdzono poprawnej rejestracji wszystkich akcji.",
    "rollback_failed": "Nie udało się w pełni potwierdzić przywrócenia konfiguracji. Zachowano prywatną kopię zapasową; nie uruchamiaj prób przed sprawdzeniem HA.",
}
REASONS = {
    "encoding": "plik nie jest poprawnym UTF-8",
    "invalid_character": "niedozwolony znak w YAML",
    "document_marker": "nieobsługiwany znacznik dokumentu YAML",
    "root_mapping": "do edycji wymagany jest blok mapowania YAML",
    "tab_indentation": "tabulator we wcięciu YAML",
    "duplicate_shell_command": "powtórzony główny klucz shell_command",
    "shell_command_shape": "nieobsługiwana postać sekcji shell_command",
    "shell_command_merge": "niejednoznaczne scalanie sekcji shell_command",
    "managed_block": "zmieniony lub źle umieszczony blok instalatora",
    "command_conflict": "powtórzona nazwa akcji diagnostycznej",
    "escaped_key": "klucz YAML wymaga pełnego parsera",
    "root_collection": "niepusta kolekcja lub alias na poziomie dokumentu",
    "container_shape": "nieobsługiwana postać kontenera konfiguracji",
    "include_syntax": "nieobsługiwana składnia include",
    "include_directory": "wymagany jest katalog include",
    "include_path": "niedozwolona ścieżka include",
    "include_limit": "przekroczony limit plików konfiguracji",
    "byte_limit": "przekroczony limit rozmiaru konfiguracji",
}


class InstallError(Exception):
    def __init__(self, code, *, http_status=None, path=None, line=None, reason=None):
        self.code = code if code in MESSAGES else "api_error"
        self.http_status = http_status if type(http_status) is int else None
        self.path = path
        self.line = line if type(line) is int and line > 0 else None
        self.reason = reason if reason in REASONS else None
        message = MESSAGES[self.code]
        if path is not None:
            # Only a relative filename and fixed reason text are reported. Do not
            # interpolate YAML lines, values, exception text or API bodies here.
            safe_path = ''.join(c if c.isprintable() else '?' for c in str(path))[:240]
            location = safe_path + (f":{self.line}" if self.line else "")
            detail = REASONS.get(self.reason, "sprawdzenie lokalnego pliku")
            message += f" Plik: {location}; przyczyna: {detail} [{self.reason or 'file_check'}]."
        super().__init__(message)


def config_error(code, *, path, base=None, line=None, reason=None):
    if path is None:
        return InstallError(code)
    try:
        relative = str(path.relative_to(base)) if base is not None else path.name
    except ValueError:
        relative = path.name
    return InstallError(code, path=relative, line=line, reason=reason)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise InstallError("redirect_rejected")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def regular_bytes(path, limit=MAX_CONFIG):
    try:
        if path.is_symlink():
            raise InstallError("unsafe_path")
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise InstallError("unsafe_path")
            data = handle.read(limit + 1)
            if len(data) > limit:
                raise InstallError("config_unreadable")
        return data
    except InstallError:
        raise
    except OSError:
        raise InstallError("config_unreadable") from None


def config_text(path, *, base=None):
    try:
        text = regular_bytes(path).decode("utf-8")
    except UnicodeError:
        raise config_error("config_layout", path=path, base=base, line=1, reason="encoding") from None
    if "\x00" in text or "\ufeff" in text:
        first = min(i for i, character in enumerate(text) if character in ("\x00", "\ufeff"))
        raise config_error("config_layout", path=path, base=base, line=text[:first].count('\n') + 1,
                           reason="invalid_character")
    return text


def within_config(base, relative):
    candidate = Path(relative)
    # Includes are interpreted by Core under /config, even when the terminal
    # exposes the same mount through a different physical path.
    if candidate.is_absolute():
        try:
            candidate = candidate.relative_to("/config")
        except ValueError:
            try:
                candidate = candidate.relative_to(base)
            except ValueError:
                raise InstallError("unsafe_path") from None
    target = base / candidate
    try:
        parts = target.relative_to(base).parts
    except ValueError:
        raise InstallError("unsafe_path") from None
    if any(p in ("", ".", "..") for p in parts):
        raise InstallError("unsafe_path")
    current = base
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise InstallError("unsafe_path")
    try:
        target.resolve().relative_to(base)
    except ValueError:
        raise InstallError("unsafe_path") from None
    return target


def render_block(indent="", *, root=False, newline="\n", legacy=False, pr7=False, pr8=False, pr9=False,
                 pr11=False, schema6=False):
    body_indent = "  " if root else indent
    lines = [indent + BEGIN]
    if root:
        lines.append("shell_command:")
    for mode, name in zip(MODES, LEGACY_COMMANDS):
        lines.append(f'{body_indent}{name}: "python3 -E -s {CORE_SCRIPT} {mode}"')
    if not legacy:
        argument = (PR7_COMPARE_ARGUMENT if pr7 else PR8_COMPARE_ARGUMENT if pr8 else
                    PR9_COMPARE_ARGUMENT if pr9 else PR11_COMPARE_ARGUMENT if pr11 else
                    SCHEMA6_COMPARE_ARGUMENT if schema6 else COMPARE_ARGUMENT)
        lines.append(f'{body_indent}{COMPARE_NAME}: "python3 -E -s {CORE_SCRIPT} {argument}"')
    lines.append(indent + END)
    return newline.join(lines) + newline


def recognized_blocks(indent="", *, root=False):
    return (render_block(indent, root=root), render_block(indent, root=root, schema6=True),
            render_block(indent, root=root, pr11=True),
            render_block(indent, root=root, pr9=True),
            render_block(indent, root=root, pr8=True),
            render_block(indent, root=root, pr7=True),
            render_block(indent, root=root, legacy=True))


def existing_managed_block(text, *, path=None, base=None):
    """Return the exact managed span, refusing edited or incomplete markers."""
    lines = text.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line.strip() == BEGIN]
    ends = [i for i, line in enumerate(lines) if line.strip() == END]
    if not starts and not ends:
        return None
    if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
        raise config_error("managed_changed", path=path, base=base, line=(starts or ends)[0] + 1,
                           reason="managed_block")
    start, end = starts[0], ends[0] + 1
    indent = lines[start][:len(lines[start]) - len(lines[start].lstrip(" "))]
    observed = "".join(lines[start:end]).replace("\r\n", "\n")
    candidates = list(recognized_blocks(indent))
    if not indent:
        candidates.extend(recognized_blocks(root=True))
    if observed not in candidates:
        raise config_error("managed_changed", path=path, base=base, line=start + 1, reason="managed_block")
    outside = "".join(lines[:start] + ['\n'] * (end - start) + lines[end:])
    check_command_conflicts(outside, path=path, base=base)
    return start, end


def upgrade_managed_block(text, managed):
    """Replace only an exact recognized managed block, preserving its surroundings."""
    start, end = managed
    lines = text.splitlines(keepends=True)
    indent = lines[start][:len(lines[start]) - len(lines[start].lstrip(' '))]
    root = lines[start + 1].rstrip('\r\n') == 'shell_command:'
    newline = '\r\n' if '\r\n' in ''.join(lines[start:end]) else '\n'
    return ''.join(lines[:start]) + render_block(indent, root=root, newline=newline) + ''.join(lines[end:])


def owned_command_names(path, *, base):
    text = config_text(path, base=base)
    managed = existing_managed_block(text, path=path, base=base)
    if managed is None:
        return set()
    block = ''.join(text.splitlines(keepends=True)[managed[0]:managed[1]])
    return set(LEGACY_COMMANDS) | ({COMPARE_NAME} if f'{COMPARE_NAME}:' in block else set())


def check_command_conflicts(text, *, path=None, base=None, line_offset=0):
    for name in COMMANDS:
        match = re.search(rf"(?:^|[\s{{,])((?:{name}|'{name}'|\"{name}\")\s*:)", text)
        if match:
            line = text[:match.start(1)].count('\n') + 1 + line_offset
            raise config_error("command_conflict", path=path, base=base, line=line, reason="command_conflict")


def check_referenced_configurations(base, edited_path):
    """Check the actual YAML include graph, including package directories.

    This is a conservative conflict scanner, not a YAML rewriter. Includes with
    unfamiliar syntax are refused. No configuration values leave this process.
    """
    visited = set()
    pending = [within_config(base, "configuration.yaml")]
    total = 0
    include_pattern = re.compile(
        r"(?:^|:\s+|-\s+)!(include|include_dir_named|include_dir_merge_named|include_dir_list|include_dir_merge_list)\s+"
        r"(?:'([^'\r\n]+)'|\"([^\"\\\r\n]+)\"|([A-Za-z0-9_./-]+))\s*(?:#.*)?$"
    )
    while pending:
        path = pending.pop()
        if path in visited:
            continue
        visited.add(path)
        if len(visited) > 1024:
            raise config_error("config_layout", path=path, base=base, line=1, reason="include_limit")
        text = config_text(path, base=base)
        total += len(text)
        if total > 16 * MAX_CONFIG:
            raise config_error("config_layout", path=path, base=base, line=1, reason="byte_limit")
        conflict_text = text
        if path == edited_path:
            managed = existing_managed_block(text, path=path, base=base)
            if managed:
                lines = text.splitlines(keepends=True)
                conflict_text = "".join(lines[:managed[0]] + ['\n'] * (managed[1] - managed[0]) + lines[managed[1]:])
        check_command_conflicts(conflict_text, path=path, base=base)
        for line_number, line in enumerate(text.splitlines(), 1):
            stripped = line.lstrip()
            if not stripped or stripped.startswith("#"):
                continue
            # Escaped/tagged/explicit keys could hide a duplicate action name.
            if (re.search(r'"[^"\n]*\\[^"\n]*"\s*:', stripped)
                    or stripped.startswith(("? ", "!!str "))):
                raise config_error("config_layout", path=path, base=base, line=line_number, reason="escaped_key")
            # Standard HA files often contain just {} (scripts) or [] (scenes,
            # automations). Empty collections cannot conceal command keys.
            empty_collection = re.fullmatch(r'(?:\{\s*\}|\[\s*\])\s*(?:#.*)?', stripped)
            if not line[0].isspace() and stripped.startswith(('{', '[', '*', '&')) and not empty_collection:
                raise config_error("config_layout", path=path, base=base, line=line_number, reason="root_collection")
            container = re.match(r'''(?:homeassistant|packages|shell_command|'homeassistant'|'packages'|'shell_command'|"homeassistant"|"packages"|"shell_command")\s*:\s*(.*)''', stripped)
            if container and container.group(1).startswith(('{', '[', '*', '&', '!secret')) and not re.fullmatch(
                r'(?:\{\s*\}|\[\s*\])\s*(?:#.*)?', container.group(1)
            ):
                raise config_error("config_layout", path=path, base=base, line=line_number, reason="container_shape")
            if stripped.count('!include') > 1:
                raise config_error("config_layout", path=path, base=base, line=line_number, reason="include_syntax")
            match = include_pattern.search(stripped)
            if not match:
                if re.search(r"(?:^|:\s+|-\s+)!include\b|!include_dir_", stripped):
                    raise config_error("config_layout", path=path, base=base, line=line_number, reason="include_syntax")
                continue
            name = next(item for item in match.groups()[1:] if item is not None)
            # Home Assistant resolves an include relative to its containing file.
            try:
                target = within_config(base, name if name.startswith('/') else str(path.parent.relative_to(base) / name))
            except InstallError as exc:
                raise config_error(exc.code, path=path, base=base, line=line_number, reason="include_path") from None
            if match.group(1) == "include":
                pending.append(target)
            else:
                # HA's include_dir loaders use os.walk: a missing optional
                # directory (for example default themes/) means no entries.
                if not target.exists():
                    continue
                if not target.is_dir():
                    raise config_error("config_layout", path=path, base=base, line=line_number, reason="include_directory")
                for root, directories, files in os.walk(target, followlinks=False):
                    for directory in directories:
                        if (Path(root) / directory).is_symlink():
                            raise InstallError("unsafe_path")
                    for filename in files:
                        if filename.endswith('.yaml'):
                            pending.append(within_config(base, str((Path(root) / filename).relative_to(base))))


def validate_yaml_surface(text, *, path=None, base=None):
    """Avoid guessing with root aliases, explicit keys or flow documents."""
    significant = [(number, line) for number, line in enumerate(text.splitlines(), 1)
                   if line.strip() and not line.lstrip().startswith("#")]
    for i, (line_number, line) in enumerate(significant):
        if line.startswith("---"):
            if i != 0 or line.strip() != "---":
                raise config_error("config_layout", path=path, base=base, line=line_number, reason="document_marker")
        elif not line[0].isspace() and not re.match(
            r"^(?:[A-Za-z0-9_][A-Za-z0-9_ .-]*|'[A-Za-z0-9_][A-Za-z0-9_ .-]*'|\"[A-Za-z0-9_][A-Za-z0-9_ .-]*\")\s*:", line
        ):
            raise config_error("config_layout", path=path, base=base, line=line_number, reason="root_mapping")
        if re.match(r"^[ \t]*\t", line):
            raise config_error("config_layout", path=path, base=base, line=line_number, reason="tab_indentation")


def append_mapping(path, text, *, base=None):
    validate_yaml_surface(text, path=path, base=base)
    managed = existing_managed_block(text, path=path, base=base)
    if managed:
        lines = text.splitlines(keepends=True)
        if "".join(lines[managed[0]:managed[1]]).replace("\r\n", "\n") not in recognized_blocks():
            raise config_error("managed_changed", path=path, base=base, line=managed[0] + 1, reason="managed_block")
        return path, upgrade_managed_block(text, managed).encode(), True
    check_command_conflicts(text, path=path, base=base)
    # A standalone include contains command keys at column zero, never a list.
    significant = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if significant and (significant[0].startswith("-") or significant[0][0].isspace()):
        raise config_error("config_layout", path=path, base=base, line=1, reason="root_mapping")
    newline = "\r\n" if "\r\n" in text else "\n"
    prefix = text + (newline if text and not text.endswith("\n") else "")
    return path, (prefix + newline + render_block(newline=newline)).encode(), False


def plan_configuration(base):
    """Return (edited path, replacement bytes, already-managed)."""
    main = within_config(base, "configuration.yaml")
    if not main.is_file():
        raise InstallError("config_missing")
    text = config_text(main, base=base)
    validate_yaml_surface(text, path=main, base=base)
    managed = existing_managed_block(text, path=main, base=base)
    root_key = re.compile(r"^(?:shell_command|'shell_command'|\"shell_command\")\s*:(.*)$")
    lines = text.splitlines(keepends=True)
    matches = [(i, root_key.match(line.rstrip("\r\n"))) for i, line in enumerate(lines)]
    matches = [(i, match) for i, match in matches if match]
    if len(matches) > 1:
        raise config_error("config_layout", path=main, base=base, line=matches[1][0] + 1, reason="duplicate_shell_command")
    if not matches:
        if managed:
            raise config_error("managed_changed", path=main, base=base, line=managed[0] + 1, reason="managed_block")
        check_command_conflicts(text, path=main, base=base)
        newline = "\r\n" if "\r\n" in text else "\n"
        prefix = text + (newline if text and not text.endswith("\n") else "")
        return main, (prefix + newline + render_block(root=True, newline=newline)).encode(), False
    index, match = matches[0]
    value = match.group(1).strip()
    include = re.fullmatch(
        r"!(include|include_dir_merge_named)\s+(?:'([^'\r\n]+)'|\"([^\"\\\r\n]+)\"|([A-Za-z0-9_./-]+))\s*(?:#.*)?", value
    )
    if include:
        if managed:
            raise config_error("managed_changed", path=main, base=base, line=managed[0] + 1, reason="managed_block")
        try:
            target = within_config(base, next(p for p in include.groups()[1:] if p is not None))
        except InstallError as exc:
            raise config_error(exc.code, path=main, base=base, line=index + 1, reason="include_path") from None
        if include.group(1) == "include":
            return append_mapping(target, config_text(target, base=base), base=base)
        if not target.is_dir():
            raise config_error("config_layout", path=main, base=base, line=index + 1, reason="include_directory")
        target = target / "midea_cloud_probe_actions.yaml"
        if target.exists() or target.is_symlink():
            content = config_text(target, base=base)
            managed = existing_managed_block(content, path=target, base=base)
            if managed is None or content not in recognized_blocks():
                raise config_error("managed_changed", path=target, base=base, line=1, reason="managed_block")
            return target, upgrade_managed_block(content, managed).encode(), True
        return target, render_block().encode(), False
    if value and not value.startswith("#"):
        raise config_error("config_layout", path=main, base=base, line=index + 1, reason="shell_command_shape")
    # Find this root mapping's end. Keep every existing byte outside the new
    # indented block, including other root keys, comments and literal commands.
    end = len(lines)
    for position in range(index + 1, len(lines)):
        line = lines[position]
        if line.strip() and not line.lstrip().startswith("#") and not line[0].isspace():
            end = position
            break
    body = "".join(lines[index + 1:end])
    children = [(number, line) for number, line in enumerate(lines[index + 1:end], index + 2)
                if line.strip() and not line.lstrip().startswith("#")]
    indent = "  "
    if children:
        first_number, first = children[0]
        indent = first[:len(first) - len(first.lstrip(" "))]
        if not indent or first.lstrip().startswith(("-", "{", "[", "<<:", "*", "&")):
            raise config_error("config_layout", path=main, base=base, line=first_number, reason="shell_command_shape")
        for line_number, line in children:
            if line.startswith(indent) and not line[len(indent):].startswith(" "):
                if re.match(r"(?:<<|'<<'|\"<<\")\s*:", line[len(indent):]):
                    raise config_error("config_layout", path=main, base=base, line=line_number, reason="shell_command_merge")
    if managed:
        start, stop = managed
        root_block = start + 1 == index and stop <= end
        inline_block = index < start < stop <= end and lines[start].rstrip("\r\n") == indent + BEGIN
        if not (root_block or inline_block):
            raise config_error("managed_changed", path=main, base=base, line=start + 1, reason="managed_block")
        return main, upgrade_managed_block(text, managed).encode(), True
    check_command_conflicts(body, path=main, base=base, line_offset=index + 1)
    newline = "\r\n" if "\r\n" in text else "\n"
    before = "".join(lines[:end])
    if before and not before.endswith("\n"):
        before += newline
    return main, (before + render_block(indent, newline=newline) + "".join(lines[end:])).encode(), False


class LocalAPI:
    def __init__(self):
        token = os.environ.get("SUPERVISOR_TOKEN")
        if not token or any(c.isspace() for c in token):
            raise InstallError("token_missing")
        self._token = token
        self._opener = build_opener(ProxyHandler({}), NoRedirect())

    def call(self, method, path, *, timeout=30):
        if (method, path) not in {
            ("GET", "/core/api/services"), ("POST", "/core/check"),
            ("POST", "/core/api/services/shell_command/reload"),
        }:
            raise InstallError("api_error")
        request = Request("http://supervisor" + path, method=method,
                          data=b"{}" if method == "POST" else None,
                          headers={"Authorization": f"Bearer {self._token}",
                                   "Content-Type": "application/json"})
        try:
            with self._opener.open(request, timeout=timeout) as response:
                if response.status != 200:
                    raise InstallError("api_error", http_status=response.status)
                raw = response.read(MAX_API_RESPONSE + 1)
            if len(raw) > MAX_API_RESPONSE:
                raise InstallError("api_response")
            return json.loads(raw)
        except InstallError:
            raise
        except HTTPError as exc:
            raise InstallError("api_error", http_status=exc.code) from None
        except (ValueError, UnicodeError):
            raise InstallError("api_response") from None
        except Exception:
            raise InstallError("api_unreachable") from None

    def commands(self):
        result = self.call("GET", "/core/api/services")
        if not isinstance(result, list):
            raise InstallError("api_response")
        domains = [d for d in result if isinstance(d, dict) and d.get("domain") == "shell_command"]
        if len(domains) != 1 or not isinstance(domains[0].get("services"), dict):
            raise InstallError("api_response")
        return set(domains[0]["services"])

    def check(self):
        result = self.call("POST", "/core/check", timeout=90)
        if not isinstance(result, dict) or result.get("result") != "ok":
            raise InstallError("check_failed")

    def reload(self):
        self.call("POST", "/core/api/services/shell_command/reload", timeout=45)


def download_sources(revision):
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise InstallError("invalid_revision")
    opener = build_opener(ProxyHandler({}), NoRedirect())
    files = {}
    for name in SOURCE_FILES:
        request = Request(f"https://raw.githubusercontent.com/{REPOSITORY}/{revision}/tools/{name}")
        try:
            with opener.open(request, timeout=30) as response:
                if response.status != 200:
                    raise ValueError
                data = response.read(MAX_SOURCE + 1)
            if not data or len(data) > MAX_SOURCE:
                raise ValueError
            compile(data.decode("utf-8"), name, "exec")
        except Exception:
            raise InstallError("source_download") from None
        files[name] = data
    return files


def ensure_private_directory(path):
    if path.is_symlink():
        raise InstallError("unsafe_path")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.stat()
    if not path.is_dir() or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o022:
        raise InstallError("unsafe_path")


def validate_managed_files(directory, config_path):
    manifest_path = directory / MANIFEST
    if not manifest_path.exists() and not manifest_path.is_symlink():
        if any((directory / name).exists() or (directory / name).is_symlink() for name in SOURCE_FILES):
            raise InstallError("managed_changed")
        return
    try:
        manifest = json.loads(regular_bytes(manifest_path, 8192))
        owned_files = set(manifest.get("files", {}))
        if (manifest.get("owner") != OWNER or manifest.get("configuration") != config_path
                or owned_files not in (set(LEGACY_SOURCE_FILES), set(SOURCE_FILES))):
            raise ValueError
        # A previous installation owns only its original three files. Never
        # claim a pre-existing, untracked LAN module while upgrading it.
        for name in set(SOURCE_FILES) - owned_files:
            if (directory / name).exists() or (directory / name).is_symlink():
                raise ValueError
        for name, digest in manifest["files"].items():
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError
            if sha256(regular_bytes(directory / name, MAX_SOURCE)) != digest:
                raise ValueError
    except Exception:
        raise InstallError("managed_changed") from None


def atomic_write(path, data, *, mode=0o600):
    if path.is_symlink():
        raise InstallError("unsafe_path")
    descriptor, temporary = tempfile.mkstemp(prefix=".midea-probe-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            os.fchmod(handle.fileno(), mode)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def install_transaction(base, writes, api, previous_commands):
    """Back up exact bytes before editing, and restore on failed check/reload."""
    backups = base / "midea-diagnostics" / "backups"
    ensure_private_directory(backups)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    backup = Path(tempfile.mkdtemp(prefix=f"ha-actions-{stamp}-", dir=backups))
    original = {}
    for number, (path, replacement) in enumerate(writes.items()):
        if path.exists() or path.is_symlink():
            old = regular_bytes(path)
            mode = stat.S_IMODE(path.stat().st_mode)
            atomic_write(backup / f"{number:02d}.bak", old)
            original[path] = (old, mode)
        else:
            original[path] = (None, 0o600)
    metadata = {str(path.relative_to(base)): {
        "backup": f"{i:02d}.bak" if original[path][0] is not None else None,
        "mode": original[path][1], "new_sha256": sha256(data),
    } for i, (path, data) in enumerate(writes.items())}
    atomic_write(backup / "manifest.json", json.dumps(metadata, indent=2).encode())
    changed = []
    reload_attempted = False
    try:
        for path, replacement in writes.items():
            atomic_write(path, replacement, mode=original[path][1])
            changed.append(path)
        print("Sprawdzam konfigurację Home Assistant…", file=sys.stderr, flush=True)
        api.check()
        print("Przeładowuję integrację shell_command…", file=sys.stderr, flush=True)
        reload_attempted = True
        api.reload()
        current = api.commands()
        if not set(COMMANDS) <= current or not previous_commands <= current:
            raise InstallError("verify_failed")
    except BaseException:
        restored = True
        for path in reversed(changed):
            try:
                if regular_bytes(path) != writes[path]:
                    raise InstallError("managed_changed")
                old, mode = original[path]
                if old is None:
                    path.unlink()
                else:
                    atomic_write(path, old, mode=mode)
            except Exception:
                restored = False
        if restored and reload_attempted:
            try:
                api.reload()
                if api.commands() != previous_commands:
                    restored = False
            except Exception:
                restored = False
        if not restored:
            raise InstallError("rollback_failed") from None
        print("Przywrócono poprzednie pliki i konfigurację.", file=sys.stderr, flush=True)
        raise
    return backup


def run(args):
    base = Path(args.ha_config).resolve()
    edited_path, configuration, already_managed = plan_configuration(base)
    check_referenced_configurations(base, edited_path)
    relative_config = str(edited_path.relative_to(base))
    work = within_config(base, "midea-diagnostics")
    directory = within_config(base, "midea-diagnostics/core-actions")
    validate_managed_files(directory, relative_config)
    api = LocalAPI()
    previous_commands = api.commands()
    owned_commands = owned_command_names(edited_path, base=base) if already_managed else set()
    if (set(COMMANDS) & previous_commands) - owned_commands:
        raise InstallError("command_conflict")
    sources = download_sources(args.revision)
    ensure_private_directory(work)
    ensure_private_directory(directory)
    with ExitStack() as stack:
        for name in ("ha-probe-install.lock", "core-probe.lock"):
            descriptor = os.open(work / name, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            lock = stack.enter_context(os.fdopen(descriptor, "w"))
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise InstallError("busy") from None
        # Recheck after taking locks; refuse a concurrent editor's changes.
        check_path, check_configuration, check_managed = plan_configuration(base)
        if (check_path, check_configuration, check_managed) != (edited_path, configuration, already_managed):
            raise InstallError("managed_changed")
        check_referenced_configurations(base, edited_path)
        validate_managed_files(directory, relative_config)
        manifest = {
            "owner": OWNER, "revision": args.revision, "configuration": relative_config,
            "action_schema_version": 7, "commands": list(COMMANDS),
            "compare_variants": list(COMPARE_VARIANTS),
            "files": {name: sha256(data) for name, data in sources.items()},
        }
        writes = {directory / name: data for name, data in sources.items()}
        writes[directory / MANIFEST] = (json.dumps(manifest, indent=2) + "\n").encode()
        writes[edited_path] = configuration
        backup = install_transaction(base, writes, api, previous_commands)
    print("Zainstalowano i potwierdzono cztery akcje diagnostyczne Midea.", flush=True)
    print("Nie uruchomiono żadnej próby klimatyzacji.", flush=True)
    print(f"Prywatna kopia zapasowa: {backup}", flush=True)
    for name in COMMANDS:
        print(f"shell_command.{name}", flush=True)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", required=True, help="Full immutable 40-character Git commit SHA")
    parser.add_argument("--ha-config", default="/config")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[0-9a-f]{40}", args.revision):
        parser.error("--revision requires a full lowercase 40-character Git commit SHA")
    try:
        return run(args)
    except InstallError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Instalacja przerwana.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Instalacja zatrzymana ({type(exc).__name__}).", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
