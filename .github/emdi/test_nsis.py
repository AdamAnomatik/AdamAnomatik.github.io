"""Offline tests. No real installer, Windows trust store or network is needed."""
from binascii import crc32
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import nsis


def record(name, size, attributes='', extra=''):
    return (f'Path = {name}\nSize = {size}\nAttributes = {attributes}\n'
            f'{extra}\n').encode()


def inner_file(name, data):
    return record(name, len(data), 'A', f'CRC = {crc32(data):08X}\nEncrypted = -\n')


PAGE = record('desktop.exe', 3) + record('EmDi.Update.exe', 3)
DATA = b'MZ1MZ2'
ELECTRON = record(r'$PLUGINSDIR\app-64.7z', 3)
PAYLOAD = inner_file('Pidjmail.exe', b'MZ1') + inner_file('EmDi.Update.exe', b'MZ2')


class NsisTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        base = Path(scratch.name)
        self.installer = base / 'release with spaces.exe'
        self.installer.write_bytes(b'Not an executable')
        self.root = base / 'вывод'
        self.root.mkdir()

    def run_extract(self, app, *responses):
        streams = iter(responses)

        def fake(archive, kind, listing, member):
            self.assertTrue(archive.is_file())
            if kind == '7z':
                self.assertEqual(archive.read_bytes(), b'7z!')
            return BytesIO(next(streams))

        with patch.object(nsis, '_seven', side_effect=fake) as tool:
            nsis.extract(self.installer, self.root, app)
        return [c.args[1:] for c in tool.call_args_list]

    def rejects(self, app, *responses):
        with self.assertRaises(ValueError):
            self.run_extract(app, *responses)
        self.assertEqual(list(self.root.iterdir()), [], 'Failed extraction left output')

    def test_simplpage_unknown_final_size_and_no_plugins(self):
        listing = record('desktop.exe', 3) + record('EmDi.Update.exe', '')
        calls = self.run_extract('simplpage', listing, DATA)
        self.assertEqual(calls, [('nsis', b, '-x!$PLUGINSDIR') for b in (True, False)])
        self.assertEqual((self.root / 'desktop.exe').read_bytes(), b'MZ1')
        self.assertEqual((self.root / 'EmDi.Update.exe').read_bytes(), b'MZ2')

    def test_simpltask_strips_app_preserves_archived_aliases(self):
        listing = (record(r'App\Simpltask.exe', 3) + record(r'App\EmDi.Update.exe', 3)
                   + record(r'App\отдел\первый.txt', 2, extra='Offset = 14\n')
                   + record(r'App\отдел\второй.txt', 2, extra='Offset = 14\n'))
        calls = self.run_extract('simpltask', listing, DATA + b'xyxy')
        self.assertEqual(calls, [('nsis', b, 'App') for b in (True, False)])
        self.assertFalse((self.root / 'App').exists())
        for name in ('первый.txt', 'второй.txt'):
            self.assertEqual((self.root / 'отдел' / name).read_bytes(), b'xy')

    def test_pidjmail_nested_x64_archive(self):
        listing = (record('resources', 0, 'D') + PAYLOAD
                   + inner_file(r'resources\app.asar', b'abc'))
        calls = self.run_extract('pidjmail', ELECTRON, b'7z!', listing, DATA + b'abc')
        self.assertEqual(calls, [('nsis', b, nsis._ELECTRON) for b in (True, False)]
                         + [('7z', b, None) for b in (True, False)])
        self.assertEqual((self.root / 'resources/app.asar').read_bytes(), b'abc')
        self.assertFalse((self.root / 'app.7z').exists())

    def test_reject_unsafe_paths(self):
        for name in ('../outside', r'a\..\outside', r'C:\outside', r'\\server\x', '/abs',
                     'x:stream', 'con.txt', 'x.', 'n /x', 'one//two', 'one/./two', 'a*',
                     '.EMDI-package.json', '$INSTDIR/a', 'Desktop.EXE', 'x\ny', 'x\0'):
            with self.subTest(name=name):
                self.rejects('simplpage', PAGE + record(name, 1), DATA + b'!')
        self.assertFalse((self.root.parent / 'outside').exists())

    def test_reject_path_conflicts_and_wrong_prefix(self):
        for rows in (record('folder', 1) + record('FOLDER/file', 1),
                     record('x/y', 1) + record('x', 1),
                     record('folder/a', 1) + record('FOLDER/A', 1)):
            self.rejects('simplpage', PAGE + rows, DATA + b'ab')
        self.rejects('simpltask', record('Simpltask.exe', 3) + PAGE)

    def test_reject_non_regular_files_and_encryption(self):
        for field in ('Hard Link = target', 'Symbolic Link = target', 'Encrypted = +',
                      'Alternate Stream = +', 'Anti = +', 'Reparse Point = x'):
            self.rejects('simplpage', PAGE + record('file', 1, extra=field + '\n'))
        self.rejects('simplpage', PAGE + record('link', 1, 'L'))

    def test_reject_missing_executables_and_invalid_pe(self):
        self.rejects('simplpage', record('desktop.exe', 3))
        self.rejects('simplpage', record('EmDi.Update.exe', 3))
        self.rejects('simplpage', PAGE, b'xyzMZ2')
        self.rejects('simplpage', PAGE, b'MZ1xyz')

    def test_reject_listing_format_and_sizes(self):
        for raw in (b'', b'Bad listing', b'Path = x\nSize = 1\nSize = 2',
                    record('desktop.exe', '') + record('EmDi.Update.exe', 3),
                    record('x', 'NaN'), record('x', '-1'), record('x', nsis._MAX_FILE + 1)):
            self.rejects('simplpage', raw)
        with patch.object(nsis, '_MAX_LIST', len(PAGE) - 1):
            self.rejects('simplpage', PAGE)
        with patch.object(nsis, '_MAX_ENTRIES', 1):
            self.rejects('simplpage', PAGE)
        with patch.object(nsis, '_MAX_TOTAL', len(DATA) - 1):
            self.rejects('simplpage', PAGE)
            self.rejects('simplpage', record('desktop.exe', 3)
                         + record('EmDi.Update.exe', ''), DATA)

    def test_reject_truncated_or_overlong_stream(self):
        for data in (b'', DATA[:-1], DATA + b'!'):
            self.rejects('simplpage', PAGE, data)

    def test_reject_wrong_or_duplicate_inner_archive(self):
        self.rejects('pidjmail', record(r'$PLUGINSDIR\app-32.7z', 3))
        self.rejects('pidjmail', ELECTRON * 2)
        self.rejects('pidjmail', ELECTRON, b'7z')
        self.rejects('pidjmail', ELECTRON, b'7z!!')

    def test_reject_inner_corruption_and_traversal(self):
        self.rejects('pidjmail', ELECTRON, b'7z!', PAYLOAD, b'MZ1MZ9')
        self.rejects('pidjmail', ELECTRON, b'7z!', PAYLOAD + inner_file('../outside', b'x'))
        self.rejects('pidjmail', ELECTRON, b'7z!', PAYLOAD + record('x', 3))

    def test_reject_unsupported_app_and_existing_files(self):
        self.rejects('other')
        existing = self.root / 'ignore.txt'
        existing.write_bytes(b'keep')
        with self.assertRaises(ValueError):
            self.run_extract('simplpage', PAGE, DATA)
        self.assertEqual(existing.read_bytes(), b'keep')


if __name__ == '__main__':
    unittest.main()
