"""The maintenance layout changes paths, never the qualification boundary."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools/release/controller'))
import index as rs


class LayoutTest(unittest.TestCase):
    def setUp(self):
        self.layout = rs.read(rs.GOV / 'test-root.json')
        self.prior = {'tests/file' + str(i) for i in range(161)} | set(self.layout['removed'])
        self.source = b'run tests/acceptance/v090/correction.test.mjs\n' * 4
        self.current = self.source.replace(b'tests/', b'test/')
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for name in self.prior.difference(self.layout['removed']):
            path = self.root / name.replace('tests/', 'test/', 1)
            path.parent.mkdir(exist_ok=True)
            path.touch()
        for name in self.layout['added']:
            (self.root / name).parent.mkdir()
            (self.root / name).touch()

    def verify(self):
        return rs.validate_layout(self.root, self.prior, self.layout, self.source, self.current)

    def test_mapped_inventory(self):
        self.assertEqual(len(self.verify()), 162)
        prior = rs.test_root(rs.read(rs.GOV / 'target.json'))
        self.assertEqual(len(prior), 162)
        self.assertEqual(len(rs.CHECKS), 7)

    def test_missing_and_linked_files(self):
        path = self.root / 'test/file0'
        path.unlink()
        with self.assertRaises(ValueError):
            self.verify()
        path.symlink_to('file1')
        with self.assertRaises(ValueError):
            self.verify()

    def test_legacy_alias_forbidden(self):
        (self.root / 'tests').symlink_to('test')
        with self.assertRaises(ValueError):
            self.verify()

    def test_workflow_scope(self):
        self.current += b'permissions: write-all\n'
        with self.assertRaises(ValueError):
            self.verify()

    def test_no_generated_declaration(self):
        folder = self.root / 'test/fixtures'
        folder.mkdir()
        (folder / 'historical-runtime-v020.d.mts').touch()
        with self.assertRaises(ValueError):
            self.verify()


if __name__ == '__main__':
    unittest.main()
