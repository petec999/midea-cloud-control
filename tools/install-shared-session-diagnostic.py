#!/usr/bin/env python3
"""Conservatively add shared-session diagnostic service to an existing HA integration.

Preserves all unrelated local source text, including C0 tracing patches.
No cloud/device traffic. Makes private backups and checks config before success.
"""
from __future__ import annotations

import argparse
import ast
from datetime import datetime, timezone
import os
from pathlib import Path
import py_compile
import shutil
import stat
import subprocess
import sys

ROOT = Path("/config/custom_components/midea_cloud_control")
BACKUP_ROOT = Path("/config/midea-diagnostics/shared-session-backups")
BEGIN_CLIENT = "# BEGIN SHARED SESSION DIAGNOSTIC CLIENT (managed)"
BEGIN_INIT = "# BEGIN SHARED SESSION DIAGNOSTIC SERVICE (managed)"

CLIENT_IMPORT = "from msmart.device.AC.command import GetGroupDataCommand, Group1Response"
CLIENT_METHOD = '''
    async def diagnostic_read(self, appliance_id: int, mode: str = "state") -> dict[str, Any]:
        """Run an allowlisted read using the integration's existing cloud session."""
        if mode not in ("state", "group1"):
            raise ValueError("Unsupported diagnostic mode")
        async with self._lock:
            if mode == "state":
                response = await self._query_locked(appliance_id)
                return {
                    "status": "ok",
                    "mode": "state",
                    "session": "integration_shared",
                    "values": {
                        "power_on": getattr(response, "power_on", None),
                        "operational_mode": getattr(response, "operational_mode", None),
                        "target_temperature": getattr(response, "target_temperature", None),
                        "indoor_temperature": getattr(response, "indoor_temperature", None),
                        "outdoor_temperature": getattr(response, "outdoor_temperature", None),
                        "fan_speed": getattr(response, "fan_speed", None),
                        "error_code": getattr(response, "error_code", None),
                    },
                }
            response = await self._send(appliance_id, GetGroupDataCommand(1))
            if not isinstance(response, Group1Response):
                raise CloudError("Group1 returned no matching decoded response")
            return {
                "status": "ok",
                "mode": "group1",
                "session": "integration_shared",
                "response_type": "Group1Response",
            }

'''

INIT_IMPORT = """import voluptuous as vol
from homeassistant.core import ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError"""

INIT_SERVICE = '''
DIAGNOSTIC_SERVICE = "diagnostic_read"
_DIAGNOSTIC_SCHEMA = vol.Schema({
    vol.Optional("mode", default="state"): vol.In(("state", "group1")),
    vol.Optional("entry_id"): str,
})


async def _async_diagnostic_read(hass: HomeAssistant, call: ServiceCall) -> dict:
    """Use a loaded integration coordinator, never a separate cloud login."""
    coordinators = hass.data.get(DOMAIN, {})
    entry_id = call.data.get("entry_id")
    if entry_id is None:
        if len(coordinators) != 1:
            raise HomeAssistantError("Specify entry_id when the integration has multiple entries")
        coordinator = next(iter(coordinators.values()))
    else:
        coordinator = coordinators.get(entry_id)
        if coordinator is None:
            raise HomeAssistantError("Requested integration entry is not loaded")
    try:
        return await coordinator.client.diagnostic_read(
            coordinator.appliance_id, mode=call.data["mode"]
        )
    except CloudError:
        raise HomeAssistantError("Diagnostic cloud read failed") from None


'''

INIT_REGISTER = '''    if not hass.services.has_service(DOMAIN, DIAGNOSTIC_SERVICE):
        async def _handle_diagnostic(call: ServiceCall) -> dict:
            return await _async_diagnostic_read(hass, call)

        hass.services.async_register(
            DOMAIN, DIAGNOSTIC_SERVICE, _handle_diagnostic,
            schema=_DIAGNOSTIC_SCHEMA,
            supports_response=SupportsResponse.ONLY,
        )
'''

INIT_REMOVE = '''        if not hass.data[DOMAIN]:
            hass.services.async_remove(DOMAIN, DIAGNOSTIC_SERVICE)
'''


def replace_one(src: str, old: str, new: str) -> str:
    if src.count(old) != 1:
        raise ValueError("Brak jednoznacznego miejsca bezpiecznej modyfikacji.")
    return src.replace(old, new, 1)


def inspect(client: str, init: str) -> None:
    c, i = ast.parse(client), ast.parse(init)
    classes = [n for n in c.body if isinstance(n, ast.ClassDef) and n.name == "MideaCloudClient"]
    if len(classes) != 1:
        raise ValueError("Niejednoznaczna klasa klienta.")
    methods = {n.name for n in classes[0].body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    if not {"_query_locked", "_send", "_confirm_locked"}.issubset(methods):
        raise ValueError("Nieznany układ metod klienta.")
    functions = {n.name for n in i.body if isinstance(n, ast.AsyncFunctionDef)}
    if not {"async_setup_entry", "async_unload_entry"}.issubset(functions):
        raise ValueError("Nieznany układ inicjalizacji integracji.")
    if "diagnostic_read" in methods or "_async_diagnostic_read" in functions:
        raise ValueError("Diagnostyka już istnieje lub jest zmodyfikowana. Nie nadpisano.")


def transform(client: str, init: str) -> tuple[str, str]:
    if any(m in s for s in (client, init) for m in (BEGIN_CLIENT, BEGIN_INIT)):
        raise ValueError("Fragment zarządzany już istnieje. Nie nadpisano.")
    inspect(client, init)
    client = replace_one(
        client, "from .protocol import transparent_send\n",
        "from .protocol import transparent_send\n\n" + BEGIN_CLIENT + "\n" + CLIENT_IMPORT + "\n"
    )
    client = replace_one(client, "    async def _confirm_locked(",
                         CLIENT_METHOD + "    async def _confirm_locked(")
    init = replace_one(init, "from .coordinator import MideaCloudCoordinator\n",
                       "from .coordinator import MideaCloudCoordinator\n\n" +
                       BEGIN_INIT + "\n" + INIT_IMPORT + "\n")
    init = replace_one(init, "\n\nasync def async_setup_entry(",
                       "\n\n" + INIT_SERVICE + "async def async_setup_entry(")
    init = replace_one(
        init, "    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator\n",
        "    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator\n" + INIT_REGISTER
    )
    init = replace_one(
        init, "        hass.data[DOMAIN].pop(entry.entry_id, None)\n",
        "        hass.data[DOMAIN].pop(entry.entry_id, None)\n" + INIT_REMOVE
    )
    ast.parse(client)
    ast.parse(init)
    return client, init


def read_local(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Niebezpieczna sciezka pliku integracji.")
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > 256000:
        raise ValueError("Nieoczekiwany typ lub rozmiar pliku.")
    with path.open("rb") as stream:
        return stream.read()


def install(apply: bool) -> None:
    if ROOT.is_symlink() or not ROOT.is_dir():
        raise ValueError("Nie znaleziono bezpiecznego katalogu integracji.")
    paths = (ROOT / "client.py", ROOT / "__init__.py")
    originals = [read_local(p) for p in paths]
    try:
        contents = [b.decode("utf-8") for b in originals]
    except UnicodeError:
        raise ValueError("Pliki nie sa poprawnym UTF-8.") from None
    if any("\r\n" in s for s in contents):
        raise ValueError("Nietypowe konce linii: zatrzymano bez zmian.")
    changes = transform(*contents)
    print("Zgodne punkty wstawienia. Lokalny kod i poprawki C0 beda zachowane.")
    if not apply:
        print("Tryb kontrolny. Niczego nie zapisano. Aby wdrozyc: --apply.")
        return
    if BACKUP_ROOT.is_symlink():
        raise ValueError("Niebezpieczny katalog kopii zapasowej.")
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(BACKUP_ROOT, 0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + str(os.getpid())
    backup = BACKUP_ROOT / stamp
    backup.mkdir(mode=0o700)
    for path, original in zip(paths, originals):
        target = backup / path.name
        target.write_bytes(original)
        target.chmod(0o600)
    print("Kopia zapasowa: " + str(backup))
    written = []
    try:
        for path, original, changed in zip(paths, originals, changes):
            if read_local(path) != original:
                raise RuntimeError("Plik zmienil sie podczas instalacji.")
            tmp = path.with_name(path.name + ".shared-session-tmp")
            if tmp.exists() or tmp.is_symlink():
                raise RuntimeError("Istnieje kolidujacy plik tymczasowy.")
            with tmp.open("x", encoding="utf-8") as stream:
                stream.write(changed)
            os.chmod(tmp, path.stat().st_mode & 0o777)
            os.replace(tmp, path)
            written.append(path)
        for path in paths:
            py_compile.compile(str(path), doraise=True)
        check = subprocess.run(["ha", "core", "check"], timeout=180, capture_output=True, text=True)
        if check.returncode:
            raise RuntimeError("Walidacja konfiguracji Home Assistant nie powiodla sie.")
    except BaseException:
        for path, original in zip(paths, originals):
            if path in written:
                path.write_bytes(original)
        print("Przywrocono oryginalne pliki. Szczegoly pozostaja w kopii.", file=sys.stderr)
        raise
    print("Instalacja i walidacja OK. Wymagany restart HA Core, aby zaladowac nowy kod.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        install(args.apply)
    except Exception as exc:
        # Never dump local source, secrets, tracebacks, or config check output.
        print("Zatrzymano bezpiecznie: " + str(exc), file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
