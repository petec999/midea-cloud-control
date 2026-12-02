#!/usr/bin/env python3
"""Targeted Q18 diagnostic install; dry run by default, no restart."""
import argparse
import ast
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path("/config/custom_components/midea_cloud_control")
MODULE = "\"\"\"Read-only Q18 query frames derived from Midea Lua 2023072401.\"\"\"\nimport secrets\n\nMODES = (\"q18_thermal\", \"q18_icheck\", \"q18_power\", \"q18_humidity\")\n\ndef crc8(data):\n    crc = 0\n    for value in data:\n        crc ^= value\n        for _ in range(8):\n            crc = (crc >> 1) ^ (0x8c if crc & 1 else 0)\n    return crc\n\ndef build_frame(mode, message_id=None):\n    if mode not in MODES:\n        raise ValueError(\"Unsupported Q18 read\")\n    mid = secrets.randbelow(254) + 1 if message_id is None else message_id\n    if not 1 <= mid <= 254:\n        raise ValueError(\"Invalid message ID\")\n    if mode in MODES[:2]:\n        body = bytes((0xb1, 1, 0x90 if mode == MODES[0] else 0x91, 0, mid))\n    else:\n        body = bytes((0x41, 0x21, 1, 0x44 if mode == MODES[2] else 0x45)) + bytes(16) + bytes((mid,))\n    body += bytes((crc8(body),))\n    frame = bytes((0xaa, 10 + len(body), 0xac, 0, 0, 0, 0, 0, 0, 3)) + body\n    return frame + bytes((-sum(frame[1:]) & 255,))\n\ndef inspect_reply(frame):\n    if not frame or len(frame) < 13 or frame[0] != 0xaa or frame[1] + 1 != len(frame) or frame[2] != 0xac or sum(frame[1:]) & 255:\n        raise ValueError(\"Invalid Q18 reply envelope\")\n    body = frame[10:-1]\n    return {\"body_type\": body[0], \"body_hex\": body.hex(), \"crc_valid\": crc8(body[:-1]) == body[-1]}\n"
BLOCK = "            if mode in MODES:\n                try:\n                    reply = await asyncio.wait_for(transparent_send(\n                        self._cloud, appliance_id, build_frame(mode), self._app_key), 25)\n                    values = inspect_reply(reply)\n                except Exception as err:\n                    raise CloudError(f\"Q18 diagnostic failed ({type(err).__name__})\") from None\n                return {\"status\": \"ok\", \"mode\": mode, \"session\": \"integration_shared\", \"values\": values}\n"

def replace(s, old, new):
    if s.count(old) != 1:
        raise ValueError("Unexpected local source; no changes made")
    return s.replace(old, new, 1)

def plan():
    if ROOT.is_symlink() or not ROOT.is_dir():
        raise ValueError("Unsafe integration directory")
    names = ("client.py", "__init__.py", "services.yaml", "q18_read.py")
    old = {}
    for name in names:
        p = ROOT / name
        if p.is_symlink() or (p.exists() and not p.is_file()):
            raise ValueError("Unsafe file")
        old[name] = p.read_bytes() if p.exists() else None
    if old["q18_read.py"] is not None:
        raise ValueError("Q18 module already exists")
    c, i, y = (old[n].decode("utf-8") for n in names[:3])
    c = replace(c, "from .protocol import transparent_send\n", "from .protocol import transparent_send\nfrom .q18_read import MODES, build_frame, inspect_reply\n")
    c = replace(c, 'if mode not in ("state", "group1"):', 'if mode not in ("state", "group1", *MODES):')
    anchor = "            response = await self._send(appliance_id, GetGroupDataCommand(1))"
    c = replace(c, anchor, BLOCK + anchor)
    i = replace(i, "from .coordinator import MideaCloudCoordinator\n", "from .coordinator import MideaCloudCoordinator\nfrom .q18_read import MODES\n")
    i = replace(i, 'vol.In(("state", "group1"))', 'vol.In(("state", "group1", *MODES))')
    anchor = "              value: group1"
    y = replace(y, anchor, anchor + "".join("\n            - label: " + m + "\n              value: " + m for m in ("q18_thermal", "q18_icheck", "q18_power", "q18_humidity")))
    for source in (c, i, MODULE):
        ast.parse(source)
    return old, dict(zip(names, (c.encode(), i.encode(), y.encode(), MODULE.encode())))

def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=ROOT, delete=False) as f:
        tmp = Path(f.name)
        f.write(data)
    try:
        if path.exists():
            os.chmod(tmp, path.stat().st_mode & 0o777)
        else:
            os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    old, new = plan()
    if not args.apply:
        print("Q18 dry run OK; no files changed")
        return
    backup = Path(tempfile.mkdtemp(prefix="q18-backup-", dir="/config"))
    for name, data in old.items():
        if data is not None:
            (backup / name).write_bytes(data)
    written = []
    try:
        for name, data in new.items():
            p = ROOT / name
            if p.is_symlink() or (p.read_bytes() if p.exists() else None) != old[name]:
                raise RuntimeError("Concurrent change")
            atomic(p, data)
            written.append(name)
        subprocess.run(["ha", "core", "check"], check=True, timeout=180, capture_output=True)
    except BaseException:
        for name in reversed(written):
            if old[name] is None:
                (ROOT / name).unlink()
            else:
                atomic(ROOT / name, old[name])
        raise
    print("Q18 installed; backup:", backup, "; restart HA Core manually")

if __name__ == "__main__":
    main()
