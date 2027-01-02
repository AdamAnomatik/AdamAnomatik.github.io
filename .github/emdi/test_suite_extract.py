"""Exercise the bundle mapping and suite integrity checks without a release ZIP."""

import hashlib
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import suite_extract
import suite_package


def _payload():
    body = {name: b"content" for name in sorted(suite_package.must)}
    body["EmDiTech/app/subdir/new.pyc"] = b"new file"
    body["EmDiTech/manifest.json"] = json.dumps({
        "platform": "windows-x64", "schema": 1, "localServerProtocol": 1,
        "version": "2.3.4", "localServer": "2.3.4", "memory": "2.3.4"
    }).encode()
    components = {}
    for part in sorted(suite_package.parts):
        components[part] = {
            "version": "2.3.4",
            "requires": {peer: "2.3.0" for peer in suite_package.parts - {part}},
            "files": {name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                      for name, data in body.items() if name.startswith(part + "/")},
        }
    body[suite_package.manifest] = json.dumps({
        "schema": 1, "protocol": 1, "components": components
    }).encode()
    return body


def _tables(body, replace=None, duplicate=False):
    prefix = "{tmp}\\bundle\\"
    names = struct.pack("<I", len(prefix) + 1) + (prefix + "*").encode("utf-16le")
    table = bytearray()
    for i, (name, data) in enumerate(body.items()):
        if name == "EmDiTech/app/subdir/new.pyc" and replace is not None:
            name = replace
        name = name.replace("/", "\\")
        raw = (prefix + name).encode("utf-16le")
        names += struct.pack("<I", len(raw)) + raw
        names += struct.pack("<109xI27x", 0 if duplicate else i)
        table.extend(struct.pack("<24xQ57x", len(data)))
    return names, table


class SuiteExtractTest(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.files = _payload()

    def map(self, **kwargs):
        return suite_extract._destinations(*_tables(self.files, **kwargs), self.root)

    def test_complete_table(self):
        self.assertEqual(self.map(), dict(enumerate(self.files)))

    def test_invalid_or_incomplete_index(self):
        names, table = _tables(self.files)
        for n, t in ((names[:-1], table), (names, table[:-1]), (names, table + bytes(89)),
                     (names, table[89:]), _tables(self.files, duplicate=True)):
            with self.assertRaises(ValueError):
                suite_extract._destinations(n, t, self.root)

    def test_unsafe_duplicate_or_foreign_name(self):
        for name in ("EmDiTech/../../other", "EmDiTech/NUL.txt", "EmDiTech/app/file:stream",
                     "Memoria//data", "Localserver/engine/abc.", "Other/file",
                     ".emdi-package.json", "EmDiTech/SUITE.JSON"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.map(replace=name)

    def test_bad_lengths_and_noncontiguous_entries(self):
        names, table = _tables(self.files)
        prefix = "{tmp}\\bundle\\".encode("utf-16le")
        start = names.index(prefix, names.index(prefix) + len(prefix)) - 4
        second = names.index(prefix, start + 4 + len(prefix)) - 4
        for n in (names[start + 4:], names[:second] + b"?" + names[second:],
                  names[:start] + struct.pack("<I", 37) + names[start + 4:],
                  names[:start] + struct.pack("<I", 2**32 - 1) + names[start + 4:]):
            with self.assertRaises(ValueError):
                suite_extract._destinations(n, table, self.root)

    def test_missing_or_oversized_manifest(self):
        self.files.pop(suite_package.manifest)
        with self.assertRaises(ValueError):
            self.map()
        self.files[suite_package.manifest] = b"x" * (4 * 1024**2)
        with self.assertRaises(ValueError):
            self.map()

    def test_nonempty_output_and_other_app(self):
        path = self.root / "existing"
        with self.assertRaises(ValueError):
            suite_extract.extract(path, self.root, "other")
        path.write_bytes(b"keep")
        with self.assertRaises(ValueError):
            suite_extract.extract(path, self.root, "emditech")
        self.assertEqual(path.read_bytes(), b"keep")

    def unpack(self, installer, root, mapper):
        # Replace only the codec. The real mapper, manifest validation, SHA-256,
        # dependency checks, and staging/cleanup paths all run.
        paths = mapper(*_tables(self.files))
        for index, content in enumerate(self.files.values()):
            dest = root / paths[index]
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)

    def extract(self):
        with patch("inno.unpack", self.unpack):
            suite_extract.extract(self.root / "unused", self.root, "emditech")

    def test_exact_payload(self):
        self.extract()
        extracted = {p.relative_to(self.root).as_posix(): p.read_bytes()
                     for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(extracted, self.files)

    def test_corruption_after_unpack_does_not_leave_output(self):
        self.files["EmDiTech/app/subdir/new.pyc"] = b"tampered"
        with self.assertRaises(ValueError):
            self.extract()
        self.assertFalse(any(self.root.iterdir()))

    def test_incompatible_modules(self):
        package = json.loads(self.files[suite_package.manifest])
        package["components"]["Memoria"]["requires"]["EmDiTech"] = "3.0.0"
        self.files[suite_package.manifest] = json.dumps(package).encode()
        with self.assertRaises(ValueError):
            self.extract()
        self.assertFalse(any(self.root.iterdir()))

    def test_inconsistent_native_version_with_correct_hash(self):
        manifest = "EmDiTech/manifest.json"
        self.files[manifest] = self.files[manifest].replace(b"2.3.4", b"2.3.5")
        package = json.loads(self.files[suite_package.manifest])
        record = package["components"]["EmDiTech"]["files"][manifest]
        record["sha256"] = hashlib.sha256(self.files[manifest]).hexdigest()
        self.files[suite_package.manifest] = json.dumps(package).encode()
        with self.assertRaises(ValueError):
            self.extract()
        self.assertFalse(any(self.root.iterdir()))

    def test_unlisted_file(self):
        self.files["Memoria/engine/extra.pyc"] = b"abc"
        with self.assertRaises(ValueError):
            self.extract()
        self.assertFalse(any(self.root.iterdir()))

    def test_duplicate_json_field(self):
        name = suite_package.manifest
        self.files[name] = b'{"schema": 1,' + self.files[name][1:]
        with self.assertRaises(ValueError):
            self.extract()
        self.assertFalse(any(self.root.iterdir()))


if __name__ == "__main__":
    unittest.main()
