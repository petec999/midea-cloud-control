#!/usr/bin/env python3
"""Safe targeted maintenance for the already installed Midea integration.

Fix HA 2026.11 climate property warnings and add the diagnostic service
description. Preserve every unrelated byte, particularly local C0 patches.
No cloud/device traffic; no automatic HA restart.
"""
from __future__ import annotations

import argparse
import ast
from datetime import datetime, timezone
from pathlib import Path
import os
import py_compile
import stat
import subprocess
import sys

ROOT = Path("/config/custom_components/midea_cloud_control")
BACKUPS = Path("/config/midea-diagnostics/maintenance-backups")
CLIMATE_RENAMES = (
    ("_attr_temperature_unit = ", "_attr_native_temperature_unit = "),
    ("def current_temperature(self)", "def native_current_temperature(self)"),
    ("def target_temperature(self)", "def native_target_temperature(self)"),
)
SERVICE_DOC = """diagnostic_read:
  name: Read Midea cloud diagnostic
  description: Read a fixed read-only diagnostic using the loaded cloud session.
  fields:
    mode:
      name: Read mode
      description: Choose the standard state reply or optional group 1.
      required: false
      default: state
      selector:
        select:
          options:
            - label: State
              value: state
            - label: Group 1
              value: group1
    entry_id:
      name: Integration entry ID
      description: Required only when multiple entries are loaded.
      required: false
      selector:
        text:
"""


def safe_file(path: Path) -> bytes | None:
    if path.is_symlink():
        raise ValueError("Symlink rejected")
    if not path.exists():
        return None
    if not path.is_file() or not stat.S_ISREG(path.stat().st_mode) or path.stat().st_size > 256000:
        raise ValueError("Unsafe existing file")
    return path.read_bytes()


def plan(existing: bytes) -> bytes:
    text = existing.decode("utf-8")
    if "\\r\\n" in text:
        raise ValueError("Unsupported line endings")
    for before, after in CLIMATE_RENAMES:
        if text.count(before) == 1 and text.count(after) == 0:
            text = text.replace(before, after, 1)
        elif text.count(before) == 0 and text.count(after) == 1:
            pass
        else:
            raise ValueError("Ambiguous climate property")
    tree = ast.parse(text)
    entity = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "MideaCloudClimate"]
    if len(entity) != 1:
        raise ValueError("Unrecognized climate entity")
    return text.encode("utf-8")


def install(apply: bool):
    if ROOT.is_symlink() or not ROOT.is_dir():
        raise ValueError("Missing or unsafe integration")
    climate, service = ROOT / "climate.py", ROOT / "services.yaml"
    original_climate, original_service = safe_file(climate), safe_file(service)
    if original_climate is None:
        raise ValueError("Missing climate.py")
    # Existing custom services description must never be replaced.
    if original_service is not None and original_service != SERVICE_DOC.encode():
        raise ValueError("Custom services.yaml exists: refusing overwrite")
    if safe_file(ROOT / "__init__.py") is None:
        raise ValueError("Missing integration initializer")
    if b"DIAGNOSTIC_SERVICE" not in (safe_file(ROOT / "__init__.py") or b""):
        raise ValueError("Shared session action not installed")
    changed = plan(original_climate)
    if not apply:
        print("Compatibility validated; dry-run only. No file changed.")
        return
    if BACKUPS.is_symlink():
        raise ValueError("Unsafe backup directory")
    BACKUPS.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(BACKUPS, 0o700)
    backup = BACKUPS / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + str(os.getpid()))
    backup.mkdir(mode=0o700)
    (backup / "climate.py").write_bytes(original_climate)
    (backup / "climate.py").chmod(0o600)
    if original_service is not None:
        (backup / "services.yaml").write_bytes(original_service)
        (backup / "services.yaml").chmod(0o600)
    changed_climate = False
    changed_service = False
    try:
        if safe_file(climate) != original_climate or safe_file(service) != original_service:
            raise RuntimeError("Files changed during setup")
        if changed != original_climate:
            tmp = ROOT / ".climate.py.maintenance-tmp"
            with tmp.open("xb") as f:
                f.write(changed)
            os.chmod(tmp, climate.stat().st_mode & 0o777)
            os.replace(tmp, climate)
            changed_climate = True
        if original_service is None:
            with service.open("xb") as f:
                f.write(SERVICE_DOC.encode())
            changed_service = True
        py_compile.compile(str(climate), doraise=True)
        check = subprocess.run(["ha", "core", "check"], timeout=180, capture_output=True)
        if check.returncode:
            raise RuntimeError("HA config check failed")
    except BaseException:
        if changed_climate:
            climate.write_bytes(original_climate)
        if changed_service:
            service.unlink(missing_ok=True)
        print("Rolled back maintenance files; saved private backup", file=sys.stderr)
        raise
    print("Maintenance installed and validated. Restart HA Core to load.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        install(args.apply)
    except Exception as exc:
        print("Stopped safely: " + type(exc).__name__ + ": " + str(exc), file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
