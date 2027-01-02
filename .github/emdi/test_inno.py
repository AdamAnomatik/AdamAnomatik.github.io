"""Self-contained Inno parser tests. Fixtures are synthetic data, never executable."""
import hashlib
import lzma
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

import inno


def _block(data, compressed=True):
    if compressed:
        data = b"\x5d\x00\x00\x20\x00" + lzma.compress(
            data, format=lzma.FORMAT_RAW, filters=[dict(id=lzma.FILTER_LZMA1, dict_size=1 << 21)])
    pieces = []
    for pos in range(0, len(data), 4096):
        part = data[pos:pos + 4096]
        pieces.append(struct.pack("<I", zlib.crc32(part)) + part)
    result = b"".join(pieces)
    header = struct.pack("<QB", len(result), int(compressed))
    return struct.pack("<I", zlib.crc32(header)) + header + result


def _entry(name, index):
    raw = name.encode("utf-16le")
    flags = "ffff0a0008000000000000" if name.startswith("{tmp}") else "ffff000002020000000000"
    if name.startswith("{app}\\Assets\\SimplPlayer.Shortcut."):
        flags = "ffff001002000000000000"
    return (struct.pack("<II", 0, len(raw)) + raw + bytes(109) +
            struct.pack("<I12x", index) + bytes.fromhex(flags))


def _installer(entries, files, *, compressed=True, stored=None, extra=b"", mutate=None):
    """entries contain (destination, index). files contain the decoded contents."""
    raw = b"".join(files) if stored is None else stored
    body = b"\0" + lzma.compress(raw + extra, format=lzma.FORMAT_RAW,
                                   filters=[dict(id=lzma.FILTER_LZMA2, dict_size=4096)])
    names = (bytes(43 * 4 + 8 * 4) + struct.pack("<II", len(entries) + 1, len(files)) +
             bytes(117) + bytes.fromhex("ffffffff000000000000000000000000ffff000800000000000001") +
             b"".join(_entry(name, index) for name, index in entries))
    table = bytearray()
    offset = 0
    for data in files:
        table.extend(struct.pack("<IIQQQQ32s16xB", 0, 0, 0, offset, len(data), len(body),
                                 hashlib.sha256(data).digest(), 0x10))
        offset += len(data)
    if mutate:
        mutate(table)
    header = (b"Inno Setup Setup Data (6.7.0)".ljust(64, b"\0") +
              struct.pack("<I", zlib.crc32(bytes(49))) + bytes(49))
    return bytearray(b"MZ" + bytes(58) + struct.pack("<I", 64) + b"PE\0\0zlb\x1a" +
                     bytes(32) + b"zlb\x1a" + body + header +
                     _block(names, compressed) + _block(table, compressed))


class InnoTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.installer = Path(temp.name) / "arbitrary-release-name.exe"
        self.root = Path(temp.name) / "payload"
        self.root.mkdir()
        self.entries = [("{app}\\SimplNote.App.exe", 0), ("{app}\\EmDi.Update.exe", 1)]
        self.files = [b"MZ host", b"MZ updater"]

    def reject(self, data, pattern=None):
        self.installer.write_bytes(data)
        with self.assertRaisesRegex(ValueError, pattern or ".+"):
            inno.extract(self.installer, self.root, "simplnote")
        self.assertEqual(list(self.root.iterdir()), [])

    def check_payload(self, data, expected, app="simplnote"):
        self.installer.write_bytes(data)
        inno.extract(self.installer, self.root, app)
        actual = {f.relative_to(self.root).as_posix(): f.read_bytes()
                  for f in self.root.rglob("*") if f.is_file()}
        self.assertEqual(actual, expected)

    def test_compressed_headers_unicode_and_shared_setup_location(self):
        entries = self.entries + [("{app}\\тест\\документ 1.txt", 2),
                                  ("{tmp}\\документ 1.txt", 2), ("{tmp}\\promo.bmp", 3)]
        data = _installer(entries, self.files + [b"abc", b"setup"])
        self.check_payload(data, {"SimplNote.App.exe": self.files[0], "EmDi.Update.exe": self.files[1],
                                  "тест/документ 1.txt": b"abc"})

    def test_uncompressed_multiblock_metadata(self):
        entries = self.entries + [("{app}\\folder\\" + str(i), i) for i in range(2, 72)]
        data = _installer(entries, self.files + [b""] * 70, compressed=False)
        self.check_payload(data, {"SimplNote.App.exe": self.files[0], "EmDi.Update.exe": self.files[1],
                                  **{f"folder/{i}": b"" for i in range(2, 72)}})

    def test_x86_conversion_resets_at_file_boundary(self):
        start = b"\xe8\0\0\0\0"
        expected = start.ljust(65536, b"\0") + start
        encoded = b"\xe8\x05\0\0\0".ljust(65536, b"\0") + b"\xe8\x05\0\x01\0"
        data = _installer(self.entries, [expected, start],
                          stored=encoded + encoded[:5],
                          mutate=lambda t: t.__setitem__(slice(88, None, 89), bytes([20, 20])))
        self.check_payload(data, {"SimplNote.App.exe": expected, "EmDi.Update.exe": start})

    def test_exclude_simplbuild_release_metadata(self):
        entries = [("{app}\\SimplBuild.exe", 0), self.entries[1], ("{app}\\.simplbuild-release", 2),
                   ("{app}\\release-manifest.json", 3), ("{app}\\ThirdParty\\.NET-LICENSE.txt", 4)]
        self.check_payload(_installer(entries, self.files + [b"-", b"{}", b"notice"]),
                           {"SimplBuild.exe": self.files[0], "EmDi.Update.exe": self.files[1],
                            "ThirdParty/.NET-LICENSE.txt": b"notice"}, "simplbuild")

    def test_ignore_version_specific_shortcut(self):
        entries = [("{app}\\SimplPlayer.App.exe", 0), self.entries[1],
                   ("{app}\\Assets\\SimplPlayer.Shortcut.20.56.182-rc.3.ico", 2)]
        self.check_payload(_installer(entries, self.files + [b"ico"]),
                           {"SimplPlayer.App.exe": self.files[0], "EmDi.Update.exe": self.files[1]},
                           "simplplayer")

    def test_invalid_archive_or_headers(self):
        data = _installer(self.entries, self.files)
        self.reject(b"")
        self.reject(data[:-4])
        self.reject(data.replace(b"6.7.0", b"6.6.0"))
        for pos in (64, 117, 130):
            damaged = data.copy()
            damaged[damaged.index(b"Inno Setup Setup Data") + pos] ^= 128
            self.reject(damaged, "CRC|Corrupt")

    def test_bad_locations_and_output_bounds(self):
        for pos, fmt, value in [(0, "I", 1), (8, "Q", 5), (16, "Q", 1), (24, "Q", (1 << 30) + 1),
                                (32, "Q", 1), (88, "B", 255)]:
            with self.subTest(pos=pos):
                self.reject(_installer(self.entries, self.files,
                                       mutate=lambda table: struct.pack_into("<" + fmt, table, pos, value)))
        data = _installer(self.entries, self.files)
        data[data.rindex(b"zlb\x1a") + 4] = 31
        self.reject(data, "dictionary")

    def test_table_holes_and_different_application(self):
        self.reject(_installer(self.entries, self.files + [b"unreferenced"]))
        self.reject(_installer([self.entries[0], ("{app}\\EmDi.Update.exe", 4)], self.files))
        self.reject(_installer([("{app}\\OtherApp.exe", 0), self.entries[1]], self.files))
        self.reject(_installer([self.entries[0], ("{app}\\Missing.exe", 1)], self.files))

    def test_wrong_hash_and_damaged_setup_only_file(self):
        entries = self.entries + [("{tmp}\\setup.ico", 2)]
        for index in (0, 1, 2):
            self.reject(_installer(entries, self.files + [b"icon"],
                                   mutate=lambda table: table.__setitem__(slice(index * 89 + 40,
                                                                               index * 89 + 72), bytes(32))),
                        "SHA-256")

    def test_stream_length(self):
        self.reject(_installer(self.entries, self.files, extra=b"unexpected"))
        self.reject(_installer(self.entries, self.files, stored=self.files[0]))

    def test_bad_paths_and_collisions(self):
        for name in (r"..\escape", "/absolute", r"C:\absolute", r"\\server\share",
                     "NUL.txt", "a:stream", ".emdi-package.json", "EMDI.UPDATE.EXE",
                     "foo.", "foo ", "folder\\", r"EmDi.Update.exe\extra", r"folder\..\file"):
            with self.subTest(name=name):
                self.reject(_installer(self.entries + [("{app}\\" + name, 2)], self.files + [b"test"]))
        self.assertFalse((self.root.parent / "escape").exists())

    def test_existing_output_directory_is_protected(self):
        marker = self.root / "existing"
        marker.write_bytes(b"keep")
        self.installer.write_bytes(_installer(self.entries, self.files))
        with self.assertRaisesRegex(ValueError, "empty"):
            inno.extract(self.installer, self.root, "simplnote")
        self.assertEqual(marker.read_bytes(), b"keep")


if __name__ == "__main__":
    unittest.main()
