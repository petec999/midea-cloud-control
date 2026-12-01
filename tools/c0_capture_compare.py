#!/usr/bin/env python3
"""Compare labeled C0 capture windows. Offline only; no device commands.

Inputs: one validated payload hex string per line, or UART RX log lines.
UART frames must match declared length, AC family, C0 and outer checksum.
Plain payloads are trusted only as already validated by their source.
A difference is a candidate, never proof of a physical measurement.
"""
import argparse
import json
import re
from pathlib import Path


TRACE = re.compile(r'C0_RESEARCH payload=([0-9a-fA-F]+)\b')
UART = re.compile(r'\bRX:\s*((?:[0-9a-fA-F]{2}\s+)*[0-9a-fA-F]{2})')


def payload_from_line(line):
    m = TRACE.search(line)
    if m:
        try:
            raw = bytes.fromhex(m.group(1))
        except ValueError:
            return None
    else:
        m = UART.search(line)
        if m:
            frame = bytes.fromhex(m.group(1))
            if (len(frame) < 29 or frame[0] != 0xaa or frame[2] != 0xac or
                    len(frame) != frame[1] + 1 or sum(frame[1:]) % 256):
                return None
            raw = frame[10:-2]
        else:
            try:
                raw = bytes.fromhex(line.strip())
            except ValueError:
                return None
    return raw if 17 <= len(raw) <= 100 and raw[0] == 0xc0 else None


def compare(a, b):
    groups = []
    for size in sorted({len(x) for x in a} & {len(x) for x in b}):
        left = [x for x in a if len(x) == size]
        right = [x for x in b if len(x) == size]
        differences = []
        for i in range(size):
            av, bv = {x[i] for x in left}, {x[i] for x in right}
            if av == bv:
                continue
            note = {11: 'known_indoor_temperature', 12: 'known_outdoor_temperature',
                    16: 'known_error_or_status_code'}.get(i, 'unassigned')
            if i == size - 1 and note == 'unassigned':
                note = 'possible_message_sequence_check_required'
            differences.append({'index': i, 'a': sorted(av), 'b': sorted(bv),
                                'disjoint': av.isdisjoint(bv), 'note': note})
        groups.append({'payload_length': size, 'samples_a': len(left), 'samples_b': len(right),
                       'enough_samples_for_screening': min(len(left), len(right)) >= 3,
                       'differences': differences})
    return {'samples_a': len(a), 'samples_b': len(b), 'groups': groups,
            'unmatched_lengths_a': sorted({len(x) for x in a} - {len(x) for x in b}),
            'unmatched_lengths_b': sorted({len(x) for x in b} - {len(x) for x in a}),
            'defrost_verified': False, 'q18_hardware_verified': False}


def read(path):
    with path.open(encoding='utf-8', errors='replace') as f:
        return [p for line in f if (p := payload_from_line(line)) is not None]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('a', type=Path)
    parser.add_argument('b', type=Path)
    args = parser.parse_args()
    result = compare(read(args.a), read(args.b))
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result['groups'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
