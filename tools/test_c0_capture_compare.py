import unittest
from c0_capture_compare import payload_from_line, compare

# Actual public UART capture, MideaUART issue #18, not a Q18 fixture.
DF = 'AA 22 AC 00 00 00 00 00 03 03 C0 01 87 66 7F 7F 00 3C 80 00 02 62 36 00 00 00 00 00 00 00 00 00 4F 89 52'
HEAT = 'AA 22 AC 00 00 00 00 00 03 03 C0 01 87 66 7F 7F 00 3C 80 00 02 60 36 00 00 00 00 00 00 00 00 00 7A D8 DA'

class Tests(unittest.TestCase):
    def test_public_capture(self):
        a, b = [payload_from_line('RX: '+s) for s in (DF, HEAT)]
        self.assertEqual(len(a), 23)
        self.assertEqual(a[16], 0)
        self.assertEqual(b[16], 0)
        r = compare([a], [b])
        self.assertEqual([x['index'] for x in r['groups'][0]['differences']], [11,22])
        self.assertFalse(r['defrost_verified'])
        self.assertFalse(r['groups'][0]['enough_samples_for_screening'])

    def test_uart_bad_checksum_and_length(self):
        self.assertIsNone(payload_from_line('RX: '+DF[:-2]+'00'))
        self.assertIsNone(payload_from_line('RX: '+DF[:-3]))

    def test_plain_and_trace(self):
        a = bytes([0xc0] + [0]*18)
        self.assertEqual(payload_from_line(a.hex()), a)
        self.assertEqual(payload_from_line('DEBUG C0_RESEARCH payload='+a.hex()), a)
        self.assertIsNone(payload_from_line('DEBUG C0_RESEARCH payload=c100'))
        self.assertIsNone(payload_from_line('DEBUG C0_RESEARCH payload=c01'))

    def test_do_not_mix_lengths(self):
        a = bytes([0xc0] + [0]*18)
        b = a + b'\x00'
        self.assertFalse(compare([a], [b])['groups'])
        self.assertEqual(compare([a], [b])['unmatched_lengths_a'], [19])

    def test_unknown_stays_candidate(self):
        a = bytearray([0xc0] + [0]*18)
        b = bytearray(a); b[8] = 32
        r = compare([bytes(a)]*3, [bytes(b)]*3)
        self.assertTrue(r['groups'][0]['enough_samples_for_screening'])
        self.assertEqual(r['groups'][0]['differences'][0]['note'], 'unassigned')
        self.assertFalse(r['defrost_verified'])

if __name__ == '__main__':
    unittest.main()
