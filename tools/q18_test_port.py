#!/usr/bin/env python3
"""Offline Midea ODU TEST response decoder; no network or device I/O.
Byte map: https://github.com/fmck3516/midea-telemetry-esphome/blob/main/FRAME-BYTES.md
Mapping verified upstream on other hardware only, not Airwell 00000Q18/0.
"""
import argparse
import json
import math
import sys
import unittest
from pathlib import Path

MODES = {0: 'off', 1: 'cool', 2: 'heat', 3: 'fan', 4: 'dry', 6: 'force_cool', 7: 'defrost'}


def ntc(b):
    if b in (0, 255):
        return None
    t = 1 / (1 / 298.15 + math.log(.81 * (255 - b) / b) / 4150) - 273.15
    return round(t * 2) / 2


def discharge(b):
    if b in (0, 254, 255):
        return None
    l = math.log((255 - b) / b)
    return round(1 / (.002873 + .0002491 * l + .000000974 * l**3) - 273.15)


def decode(raw):
    if len(raw) != 10:
        raise ValueError('invalid_length')
    if raw == b'\xff' * 10:
        raise ValueError('no_response')
    if sum(raw) % 256:
        raise ValueError('bad_checksum')
    if raw[0] != 0x55 or raw[1] > 6:
        raise ValueError('invalid_response_header')
    kind = raw[1]
    values = {}
    if kind == 0:
        values = {key: ntc(raw[i]) for i, key in enumerate(('T1_C', 'T2_C', 'T3_C', 'T4_C'), 2)}
        values.update(TP_C=discharge(raw[6]), outdoor_fan_rpm=int.from_bytes(raw[7:9], 'little'))
    elif kind == 1:
        # Preserve current ADC only: upstream standby baseline is not measured on Q18.
        values = {'current_raw': raw[2], 'input_voltage_V': raw[3] * 32 // 25 + 40,
                  'eev_steps': int.from_bytes(raw[5:7], 'little')}
    elif kind == 2:
        # 0 Hz is legitimate. Reject out-of-range values per HDH service display range.
        values = {'FT_Hz': raw[2] if raw[2] <= 159 else None,
                  'Fr_Hz': raw[3] if raw[3] <= 159 else None,
                  'error_masks': list(raw[4:8]), 'mode_raw': raw[8],
                  'operating_mode': MODES.get(raw[8]),
                  'defrost': raw[8] == 7 if raw[8] in MODES else None}
    # Types 3–6 and unknown fields remain raw, not invented measurements.
    return {'type': kind, 'raw': raw.hex(), 'candidate_values': values}


def analyze(lines):
    accepted, rejected = [], []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            raw = bytes.fromhex(line.strip())
        except ValueError:
            rejected.append({'line': number, 'reason': 'invalid_hex'})
            continue
        try:
            accepted.append({'line': number, **decode(raw)})
        except ValueError as exc:
            rejected.append({'line': number, 'reason': str(exc)})
    return {'transport': 'odu_test_port_offline', 'q18_hardware_verified': False,
            'source': 'user_supplied_frames_unverified', 'live_measurements': False,
            'types_seen': sorted({x['type'] for x in accepted}),
            'accepted': accepted, 'rejected': rejected}


def frame(kind, payload):
    body = bytes([0x55, kind, *payload])
    return body + bytes([-sum(body) % 256])


class Regression(unittest.TestCase):
    def test_upstream_example(self):
        a = decode(bytes.fromhex('55006D457671401F03B0'))['candidate_values']
        self.assertEqual(a['outdoor_fan_rpm'], 799)
        self.assertEqual(a['T1_C'], 23.5)

    def test_checksum_error(self):
        with self.assertRaisesRegex(ValueError, 'bad_checksum'):
            decode(bytes.fromhex('55016D457671401F03B0'))

    def test_frequency_defrost(self):
        a = decode(frame(2, [48, 44, 0, 0, 0, 0, 7]))['candidate_values']
        self.assertEqual((a['FT_Hz'], a['Fr_Hz'], a['defrost']), (48, 44, True))

    def test_zero_and_unknown_mode(self):
        a = decode(frame(2, [0, 0, 0, 0, 0, 0, 255]))['candidate_values']
        self.assertEqual(a['Fr_Hz'], 0)
        self.assertIsNone(a['defrost'])
        self.assertIsNone(decode(frame(2, [255, 255, 0, 0, 0, 0, 0]))['candidate_values']['FT_Hz'])

    def test_fault_sentinels(self):
        a = decode(frame(0, [0, 255, 0, 255, 254, 0, 0]))['candidate_values']
        self.assertTrue(all(a[k] is None for k in ('T1_C', 'T2_C', 'T3_C', 'T4_C', 'TP_C')))
        self.assertEqual(a['outdoor_fan_rpm'], 0)

    def test_no_response_and_short(self):
        for raw, reason in [(b'\xff' * 10, 'no_response'), (b'\x55', 'invalid_length')]:
            with self.assertRaisesRegex(ValueError, reason):
                decode(raw)

    def test_no_control_frames_or_unknown_type(self):
        for raw in [bytes.fromhex('AA000000000000000056'), frame(7, [0] * 7)]:
            with self.assertRaisesRegex(ValueError, 'invalid_response_header'):
                decode(raw)

    def test_no_stale_merging_or_false_power(self):
        r = analyze([frame(2, [40, 35, 0, 0, 0, 0, 2]).hex(), frame(1, [10, 150, 0, 0, 0, 22, 0]).hex(), 'oops'])
        self.assertFalse(r['q18_hardware_verified'])
        self.assertFalse(r['live_measurements'])
        self.assertEqual(r['types_seen'], [1, 2])
        self.assertNotIn('Fr_Hz', r['accepted'][1]['candidate_values'])
        self.assertNotIn('power_W', r['accepted'][1]['candidate_values'])
        self.assertEqual(r['rejected'][0]['reason'], 'invalid_hex')

    def test_undecoded_type_retains_raw(self):
        raw = frame(6, [0] * 7)
        self.assertEqual(decode(raw), {'type': 6, 'raw': raw.hex(), 'candidate_values': {}})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', nargs='?', type=Path, help='Text file: one response hex string per line')
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args()
    if args.self_test:
        if args.capture:
            parser.error('--self-test cannot be combined with a capture')
        return 0 if unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Regression)).wasSuccessful() else 1
    if args.capture is None:
        parser.error('capture or --self-test required')
    with args.capture.open(encoding='ascii') as f:
        report = analyze(f)
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report['accepted'] and not report['rejected'] else 2


if __name__ == '__main__':
    sys.exit(main())
