import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('installer', Path(__file__).with_name('install-c0-research.py'))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)

class Tests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.root = Path(d.name) / 'integration'; self.root.mkdir()
        self.backup = Path(d.name) / 'backup'
        self.old = b'x = 1\n'; self.new = b'x = 2\n'; self.helper = b'y = 1\n'
        (self.root / 'sensor.py').write_bytes(self.old)
        self.files = {'sensor.py': (m.blob(self.old),m.blob(self.new)), 'helper.py': (None,m.blob(self.helper))}
        self.fetch = lambda name: {'sensor.py':self.new,'helper.py':self.helper}[name]

    def test_preflight_apply_and_idempotency(self):
        changes=m.prepare(self.root,self.fetch,self.files)
        self.assertEqual((self.root/'sensor.py').read_bytes(),self.old)
        b=m.apply(self.root,self.backup,changes)
        self.assertEqual((b/'sensor.py').read_bytes(),self.old)
        self.assertTrue((b/'helper.py.absent').exists())
        self.assertEqual((self.root/'sensor.py').read_bytes(),self.new)
        self.assertEqual(m.prepare(self.root,self.fetch,self.files),{})

    def test_wrong_version(self):
        (self.root/'sensor.py').write_bytes(b'x = 3\n')
        with self.assertRaisesRegex(ValueError,'installed version mismatch'):
            m.prepare(self.root,self.fetch,self.files)
        self.assertFalse((self.root/'helper.py').exists())

    def test_wrong_download(self):
        with self.assertRaisesRegex(ValueError,'pinned blob mismatch'):
            m.prepare(self.root,lambda _: b'x = 3\n',self.files)
        self.assertEqual((self.root/'sensor.py').read_bytes(),self.old)

    def test_failed_write_rolls_back(self):
        changes=m.prepare(self.root,self.fetch,self.files)
        original=m.atomic_write
        def fail(path,data,mode):
            if path == self.root/'helper.py': raise OSError('simulated')
            original(path,data,mode)
        with patch.object(m,'atomic_write',side_effect=fail),self.assertRaises(OSError):
            m.apply(self.root,self.backup,changes)
        self.assertEqual((self.root/'sensor.py').read_bytes(),self.old)
        self.assertFalse((self.root/'helper.py').exists())

if __name__ == '__main__': unittest.main()
