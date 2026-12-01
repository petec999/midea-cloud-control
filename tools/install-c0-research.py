#!/usr/bin/env python3
"""Install the pinned C0 research patch; no AC commands or automatic HA restart."""
import argparse
import hashlib
import os
import stat
import tempfile
from pathlib import Path
from urllib.request import urlopen

REVISION = 'b511c5c35de561ba8fe88cee8eb024c7e1976a0d'
PREFIX = 'https://raw.githubusercontent.com/petec999/midea-cloud-control/' + REVISION + '/custom_components/midea_cloud_control/'
# (accepted production blob, pinned research blob); None means absent.
FILES = {
    'c0_diagnostics.py': (None, '772d8b8aa72b66234aee431cc8178f3581278324'),
    'sensor.py': ('0f2b984876ffd02cc298710d8b9306cba899ddee', '41f3ef96ef74e75891607be6d1cbba93a22cb180'),
    'coordinator.py': ('01a2a54df7ae88c0c81fc04c0e25e0772583f739', 'c797d7fd1353b4ce5318164eeb995ab0dee1c939'),
}


def blob(data):
    if data is None:
        return None
    return hashlib.sha1(f'blob {len(data)}\0'.encode() + data).hexdigest()


def read_file(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f'not a regular file: {path.name}')
    return path.read_bytes() if path.exists() else None


def fetch(name):
    with urlopen(PREFIX + name, timeout=15) as response:
        data = response.read(100_001)
    if len(data) > 100_000:
        raise ValueError('unexpected download length')
    return data


def atomic_write(path, data, mode):
    fd, tmp = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def prepare(root, download=fetch, files=FILES):
    if not root.is_dir() or root.is_symlink():
        raise ValueError('integration directory missing or symlinked')
    changes = {}
    for name, (base, target) in files.items():
        p = root / name
        before = read_file(p)
        actual = blob(before)
        if actual == target:
            continue
        if actual != base:
            raise ValueError(f'installed version mismatch: {name}; nothing changed')
        after = download(name)
        if blob(after) != target:
            raise ValueError(f'pinned blob mismatch: {name}; nothing changed')
        compile(after, name, 'exec')
        mode = stat.S_IMODE(p.stat().st_mode) if before is not None else 0o644
        changes[name] = (before, after, mode)
    return changes


def apply(root, backups, changes):
    if not changes:
        return None
    backups.mkdir(parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix='c0-', dir=backups))
    # All backups complete before writing any integration files.
    for name, (before, _, mode) in changes.items():
        if before is not None:
            atomic_write(backup / name, before, 0o600)
        else:
            atomic_write(backup / (name + '.absent'), b'', 0o600)
    for name, (before, _, _) in changes.items():
        if read_file(root / name) != before:
            raise ValueError(f'file changed during preflight: {name}; nothing changed')
    written = []
    try:
        for name, (_, after, mode) in changes.items():
            atomic_write(root / name, after, mode)
            written.append(name)
    except BaseException:
        for name in reversed(written):
            before, _, mode = changes[name]
            if before is None:
                (root / name).unlink()
            else:
                atomic_write(root / name, before, mode)
        raise
    return backup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=Path('/config'))
    parser.add_argument('--apply', action='store_true', help='write verified patch after preflight')
    args = parser.parse_args()
    root = args.config / 'custom_components/midea_cloud_control'
    try:
        changes = prepare(root)
        if not changes:
            print('Pinned patch already installed; no files changed.')
        elif not args.apply:
            print('Preflight OK; no files changed. Verified:', ', '.join(changes))
        else:
            backup = apply(root, args.config / 'midea-diagnostics/c0-research-backups', changes)
            print('Patch written. Backup:', backup)
            print('Home Assistant Core restart required to load new Python code. No restart performed.')
    except (OSError, ValueError, SyntaxError) as exc:
        parser.exit(2, f'Installation stopped: {exc}\n')


if __name__ == '__main__':
    main()
