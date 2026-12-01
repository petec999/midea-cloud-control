#!/usr/bin/env python3
"""Prepare and run one read-only Midea /new probe from the HA terminal.

This launcher reads no credentials. The diagnostic subprocess reads the one
selected Home Assistant config entry locally. Its sanitized JSON report is
saved with private permissions; the Home Assistant configuration is not edited.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.request import urlopen
import venv


REPOSITORY = "petec999/midea-cloud-control"
FILES = ("cloud_new_transport.py", "probe-cloud-new.py", "cloud_report_publication.py")
DEPENDENCIES = {
    "msmart-ng": "2026.11.1",
    "pycryptodome": "4.7.0",
    "aiohttp": "3.14.5",
}
MAX_SOURCE_BYTES = 256 * 1024
MAX_REPORT_BYTES = 128 * 1024


class LauncherError(Exception):
    """An explanation suitable for the local terminal, without exception data."""


def private_directory(path: Path) -> None:
    if path.is_symlink():
        raise LauncherError("Katalog diagnostyki nie może być dowiązaniem.")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.is_dir() or path.stat().st_uid != os.getuid():
        raise LauncherError("Katalog diagnostyki musi należeć do bieżącego użytkownika.")
    path.chmod(0o700)


def download_sources(destination: Path, revision: str) -> None:
    if re.fullmatch(r"[0-9a-f]{40}", revision) is None:
        raise LauncherError("Wymagany jest pełny, 40-znakowy identyfikator wersji Git.")
    for name in FILES:
        url = f"https://raw.githubusercontent.com/{REPOSITORY}/{revision}/tools/{name}"
        try:
            with urlopen(url, timeout=30) as response:
                content = response.read(MAX_SOURCE_BYTES + 1)
            if not content or len(content) > MAX_SOURCE_BYTES:
                raise ValueError("unexpected source size")
            source = content.decode("utf-8")
            compile(source, name, "exec")
        except Exception as exc:
            raise LauncherError(
                f"Nie udało się pobrać skryptów diagnostycznych ({type(exc).__name__})."
            ) from None
        target = destination / name
        with target.open("xb") as output:
            output.write(content)
        target.chmod(0o600)


def prepare_python(directory: Path) -> Path:
    environment = directory / "venv"
    if environment.is_symlink():
        raise LauncherError("Środowisko diagnostyki nie może być dowiązaniem.")
    python = environment / "bin" / "python"
    if not python.is_file():
        print("Tworzę osobne środowisko diagnostyki…", file=sys.stderr, flush=True)
        venv.EnvBuilder(with_pip=True).create(environment)
    check_code = (
        "import importlib.metadata as m,json; "
        f"print(json.dumps({{n:m.version(n) for n in {tuple(DEPENDENCIES)!r}}}))"
    )
    checked = subprocess.run(
        [str(python), "-I", "-c", check_code], capture_output=True, text=True, timeout=20
    )
    try:
        ready = checked.returncode == 0 and json.loads(checked.stdout) == DEPENDENCIES
    except (ValueError, TypeError):
        ready = False
    if not ready:
        print("Instaluję biblioteki do osobnego środowiska…", file=sys.stderr, flush=True)
        installed = subprocess.run(
            [str(python), "-I", "-m", "pip", "install", "--disable-pip-version-check",
             "--quiet", *(f"{name}=={version}" for name, version in DEPENDENCIES.items())],
            stdout=sys.stderr, stderr=sys.stderr,
        )
        if installed.returncode:
            raise LauncherError("Instalacja bibliotek nie powiodła się. Test nie został uruchomiony.")
    return python


def save_report(directory: Path, report: dict) -> Path:
    encoded = (json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    if len(encoded) > MAX_REPORT_BYTES:
        raise LauncherError("Raport przekroczył dozwolony rozmiar.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    target = directory / f"cloud-new-{stamp}.json"
    # A private temporary file and atomic rename avoid partial reports.
    descriptor, temporary_name = tempfile.mkstemp(prefix=".report-", dir=directory)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(encoded)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def publish_to_home_assistant(source: Path, report: dict) -> bool:
    """Publish the validated diagnostic using the add-on's local HA API access."""
    try:
        spec = importlib.util.spec_from_file_location(
            "cloud_report_publication", source / "cloud_report_publication.py"
        )
        if spec is None or spec.loader is None:
            raise RuntimeError("Missing publication module")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except Exception as exc:
        print(f"Publikacja raportu w HA niedostępna ({type(exc).__name__}).", file=sys.stderr)
        return False
    try:
        module.publish_report(report)
    except module.PublicationError as exc:
        print(f"Raport zachowany lokalnie; publikacja w HA nie powiodła się ({exc.code}).", file=sys.stderr)
        return False
    except Exception as exc:
        print(f"Raport zachowany lokalnie; publikacja w HA nie powiodła się ({type(exc).__name__}).", file=sys.stderr)
        return False
    print("Raport dostępny w HA: sensor.midea_cloud_probe", file=sys.stderr, flush=True)
    return True


def run(args: argparse.Namespace) -> int:
    config = Path(args.ha_config).resolve()
    if not (config / ".storage" / "core.config_entries").is_file():
        raise LauncherError("Nie znaleziono konfiguracji HA. Uruchom tę komendę w terminalu Home Assistant.")
    workspace = config / "midea-diagnostics"
    private_directory(workspace)
    reports = workspace / "reports"
    private_directory(reports)
    lock_path = workspace / "probe.lock"
    descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise LauncherError("Inna próba Midea już trwa. Nie uruchomiono kolejnej.") from None
        with tempfile.TemporaryDirectory(prefix="source-", dir=workspace) as source_name:
            source = Path(source_name)
            download_sources(source, args.revision)
            python = prepare_python(workspace)
            print("Uruchamiam odczyt kontrolny → grupę 1 → odczyt kontrolny…", file=sys.stderr, flush=True)
            completed = subprocess.run(
                [str(python), "-E", "-s", str(source / "probe-cloud-new.py"),
                 "--ha-config", str(config), "--device", args.device,
                 "--region", args.region],
                stdout=subprocess.PIPE, text=True, timeout=210,
            )
            if len(completed.stdout.encode("utf-8")) > MAX_REPORT_BYTES:
                raise LauncherError("Nieprawidłowy rozmiar odpowiedzi skryptu.")
            try:
                report = json.loads(completed.stdout)
                if not isinstance(report, dict):
                    raise ValueError("report is not an object")
            except (ValueError, TypeError):
                raise LauncherError(
                    "Skrypt nie zwrócił raportu JSON. Szczegóły są w komunikacie powyżej."
                ) from None
            report["source_revision"] = args.revision
            saved = save_report(reports, report)
            publish_to_home_assistant(source, report)
            print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), flush=True)
            print(f"Raport zapisany: {saved}", file=sys.stderr, flush=True)
            if completed.returncode not in (0, 1, 2):
                raise LauncherError("Próba została przerwana; zapisano dostępny raport.")
            return completed.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", required=True, help="Full 40-character Git commit SHA")
    parser.add_argument("--ha-config", default="/config")
    parser.add_argument("--device", default="Jaśminowa", help="Exact configured appliance name")
    parser.add_argument("--region", choices=("global", "eu", "us"), default="global")
    args = parser.parse_args(argv)
    if re.fullmatch(r"[0-9a-f]{40}", args.revision) is None:
        parser.error("--revision requires a full lowercase 40-character Git commit SHA")
    try:
        return run(args)
    except KeyboardInterrupt:
        print("Próba przerwana.", file=sys.stderr)
        return 130
    except LauncherError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"Uruchomienie zatrzymane ({type(exc).__name__}).", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
