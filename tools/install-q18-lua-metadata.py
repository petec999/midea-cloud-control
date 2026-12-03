#!/usr/bin/env python3
"""Add the bounded Q18 metadata read to the installed diagnostic; no restart.
Dry-run unless --apply. Never accesses account/device data or sends commands.
"""
from __future__ import annotations

import argparse
import ast
import os
from pathlib import Path
import stat
import subprocess
import tempfile

ROOT = Path("/config/custom_components/midea_cloud_control")
BACKUPS = Path("/config/midea-diagnostics/lua-metadata-backups")
MODULE = "\"\"\"Fixed model-only Lua metadata probe, using an existing authorized session.\n\nThe synthetic SN-shaped lookup is the public model lookup implemented by\nmidea-lan PR #341. It is not a real appliance identity or a token request.\nNever use it with device-control or authentication endpoints.\n\"\"\"\nfrom __future__ import annotations\n\nimport asyncio\nfrom datetime import datetime\nimport logging\nimport re\nfrom typing import Any\n\nMODE = \"q18_lua_metadata\"\nENDPOINT = \"/v1/appliance/protocol/lua/luaGetCbc\"\nMODEL = \"00000Q18\"\nARCHIVED_REVISION = \"2023072401\"\n# Manufacturer 0000 selects the public generic Midea definition, not an\n# independently verified Airwell OEM-specific definition.\nMANUFACTURER = \"0000\"\n\n\ndef lookup_fields() -> dict[str, str]:\n    \"\"\"Build the public SN8 lookup key, never reading a real serial.\"\"\"\n    synthetic = \"0000AC000\" + MODEL + \"0\" * 15\n    return {\n        \"applianceSn\": synthetic,\n        \"applianceType\": \"0xac\",\n        \"applianceMFCode\": MANUFACTURER,\n        \"modelNumber\": \"0\",\n        \"version\": \"0\",\n    }\n\n\ndef summarize_metadata(response: Any) -> dict[str, Any]:\n    \"\"\"Return only constrained metadata, never a URL, filename or raw body.\"\"\"\n    result = {\n        \"status\": \"empty\" if response is None else \"unverified_metadata\",\n        \"mode\": MODE,\n        \"session\": \"integration_shared\",\n        \"lookup_scope\": \"generic_model_not_device_bound\",\n        \"protocol_model\": MODEL,\n        \"lookup_subtype\": 0,\n        \"manufacturer\": MANUFACTURER,\n        \"protocol_revision\": None,\n        \"same_revision_as_archive\": None,\n        \"download_reference_present\": False,\n        \"physical_measurements\": False,\n    }\n    if not isinstance(response, dict):\n        return result\n    url = response.get(\"url\")\n    result[\"download_reference_present\"] = isinstance(url, str) and bool(url)\n    name = response.get(\"fileName\")\n    match = re.fullmatch(r\"T_0000_AC_00000Q18_([0-9]{10})\\.lua\", name) if isinstance(name, str) else None\n    if not match:\n        return result\n    revision = match.group(1)\n    try:\n        datetime.strptime(revision[:8], \"%Y%m%d\")\n    except ValueError:\n        return result\n    result.update(\n        status=\"model_metadata_returned\",\n        protocol_revision=revision,\n        same_revision_as_archive=(revision == ARCHIVED_REVISION),\n    )\n    return result\n\n\nasync def read_metadata(cloud: Any) -> dict[str, Any]:\n    \"\"\"One bounded API invocation; no login, download, or appliance frames.\n\n    The library itself may retry transient HTTPS failures. Refuse debug\n    logging because older library versions log request/response data.\n    \"\"\"\n    if cloud is None:\n        raise ValueError(\"no_existing_session\")\n    if logging.getLogger(\"midealocal.cloud\").isEnabledFor(logging.DEBUG):\n        raise ValueError(\"cloud_debug_logging_enabled\")\n    data = cloud._make_general_data()\n    if not isinstance(data, dict):\n        raise ValueError(\"unsupported_cloud_client\")\n    response = await asyncio.wait_for(\n        cloud._api_request(\n            endpoint=ENDPOINT,\n            data={**data, **lookup_fields()},\n            raise_for_error=True,\n        ),\n        timeout=15,\n    )\n    return summarize_metadata(response)\n"
FILES = ("client.py", "__init__.py", "services.yaml", "q18_lua_metadata.py")
CLIENT_EDITS = (
    (
        "from .q18_read import MODES, build_frame, inspect_reply\n",
        "from .q18_read import MODES, build_frame, inspect_reply\nfrom .q18_lua_metadata import MODE as LUA_METADATA_MODE, read_metadata\n",
    ),
    (
        'if mode not in ("state", "group1", *MODES):',
        'if mode not in ("state", "group1", LUA_METADATA_MODE, *MODES):',
    ),
    (
        '        async with self._lock:\n            if mode == "state":',
        '        async with self._lock:\n            if mode == LUA_METADATA_MODE:\n'
        '                if self._cloud_name != "NetHome Plus":\n'
        '                    raise CloudError("Lua metadata probe requires NetHome Plus")\n'
        '                try:\n'
        '                    return await read_metadata(self._cloud)\n'
        '                except Exception:\n'
        '                    raise CloudError("Lua metadata probe failed") from None\n'
        '            if mode == "state":',
    ),
)
INIT_EDITS = (
    (
        "from .q18_read import MODES\n",
        "from .q18_read import MODES\nfrom .q18_lua_metadata import MODE as LUA_METADATA_MODE\n",
    ),
    (
        'vol.In(("state", "group1", *MODES))',
        'vol.In(("state", "group1", LUA_METADATA_MODE, *MODES))',
    ),
)
SERVICE_ANCHOR = "              value: q18_humidity\n"
SERVICE_INSERT = (
    SERVICE_ANCHOR
    + "            - label: Q18 Lua metadata (generic model, CBC)\n"
      "              value: q18_lua_metadata\n"
)


def read_regular(path: Path) -> bytes | None:
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f"Unsafe file: {path.name}")
    if not path.exists():
        return None
    if path.stat().st_size > 256_000:
        raise ValueError(f"Unexpected size: {path.name}")
    return path.read_bytes()


def patch(text: str, edits) -> str:
    """Replace only unique exact anchors; accept an already applied edit."""
    for before, after in edits:
        if text.count(after) == 1:
            # Remove the existing replacement before checking for another
            # old anchor; some replacement blocks contain the original prefix.
            if before in text.replace(after, "", 1):
                raise ValueError("Duplicate diagnostic anchor")
            continue
        if text.count(before) != 1 or after in text:
            raise ValueError("Unexpected local source; refusing overwrite")
        text = text.replace(before, after, 1)
    return text


def plan(root: Path = ROOT):
    if not root.is_dir() or root.is_symlink():
        raise ValueError("Unsafe or missing integration directory")
    old = {name: read_regular(root / name) for name in FILES}
    if any(old[n] is None for n in FILES[:3]) or read_regular(root / "q18_read.py") is None:
        raise ValueError("Q18 diagnostic prerequisite is missing")
    if old[FILES[3]] not in (None, MODULE.encode()):
        raise ValueError("Different metadata module already installed")
    c, i, y = (old[n].decode("utf-8") for n in FILES[:3])
    if any("\r" in s for s in (c, i, y)):
        raise ValueError("Unsupported line endings")
    c = patch(c, CLIENT_EDITS)
    i = patch(i, INIT_EDITS)
    # Some local installs omit a final newline.
    y = patch(y, ((SERVICE_ANCHOR, SERVICE_INSERT),))
    for source in (c, i, MODULE):
        ast.parse(source)
    new = dict(zip(FILES, (c.encode(), i.encode(), y.encode(), MODULE.encode())))
    return {name: (old[name], new[name]) for name in FILES if old[name] != new[name]}


def atomic(path: Path, data: bytes, mode: int):
    fd, filename = tempfile.mkstemp(prefix=".q18-lua-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.chmod(filename, mode)
        os.replace(filename, path)
    finally:
        Path(filename).unlink(missing_ok=True)


def apply(root: Path, backups: Path, changes, check):
    if not changes:
        return None
    if backups.is_symlink():
        raise ValueError("Unsafe backup directory")
    backups.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix="metadata-", dir=backups))
    modes = {}
    for name, (old, _) in changes.items():
        path = root / name
        if read_regular(path) != old:
            raise ValueError("Local files changed before backup")
        modes[name] = stat.S_IMODE(path.stat().st_mode) if old is not None else 0o644
        atomic(backup / (name if old is not None else name + ".absent"),
               old if old is not None else b"", 0o600)
    written = []
    try:
        for name, (old, new) in changes.items():
            path = root / name
            if read_regular(path) != old:
                raise ValueError("Local files changed during install")
            atomic(path, new, modes[name])
            written.append(name)
        check()
    except BaseException:
        for name in reversed(written):
            old, new = changes[name]
            path = root / name
            # Don't overwrite an unrelated concurrent edit.
            if read_regular(path) != new:
                raise RuntimeError(f"Concurrent edit during rollback; restore private backup: {backup}") from None
            if old is None:
                path.unlink()
            else:
                atomic(path, old, modes[name])
        raise
    return backup


def check_ha():
    subprocess.run(["ha", "core", "check"], timeout=180, check=True, capture_output=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    changes = plan()
    if not changes:
        print("Already installed; no files changed.")
    elif not args.apply:
        print("Preflight passed; no files changed:", ", ".join(changes))
    else:
        backup = apply(ROOT, BACKUPS, changes, check_ha)
        print("Installed and configuration check passed. Backup:", backup)
        print("Restart HA Core explicitly to load the new code; no restart performed.")


if __name__ == "__main__":
    main()
