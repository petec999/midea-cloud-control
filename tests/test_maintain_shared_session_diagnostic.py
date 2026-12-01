import importlib.util
from pathlib import Path
import unittest

p = Path(__file__).resolve().parents[1] / "tools" / "maintain-shared-session-diagnostic.py"
spec = importlib.util.spec_from_file_location("maintain_midea", p)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

CLIMATE = """class MideaCloudClimate:
    _attr_temperature_unit = 1
    def current_temperature(self): return 24
    def target_temperature(self): return 23
    # LOCAL C0 PATCH
"""

class TestMaintenance(unittest.TestCase):
    def test_patch_preserves_local_c0_and_is_idempotent(self):
        new = m.plan(CLIMATE.encode())
        self.assertIn(b"LOCAL C0 PATCH", new)
        self.assertIn(b"native_current_temperature", new)
        self.assertIn(b"native_target_temperature", new)
        self.assertIn(b"_attr_native_temperature_unit", new)
        self.assertEqual(m.plan(new), new)

    def test_ambiguous_names_fail_closed(self):
        bad = CLIMATE + "def current_temperature(self): pass\n"
        with self.assertRaises((ValueError, SyntaxError)):
            m.plan(bad.encode())
