"""Read the unencrypted, single-stream Inno Setup 6.7 layout used by EmDi.

The installer is data only. No executable, Pascal script, plugin or embedded
installer runs. Check all file hashes, including omitted setup-only resources.
"""
import hashlib
import lzma
import mmap
from pathlib import Path
import re
import struct
import tempfile
import zlib

from common import need, safe_path


_MIB = 1024 * 1024
_HEADER = b"Inno Setup Setup Data (6.7.0)".ljust(64, b"\0")
_LOCATION = struct.Struct("<IIQQQQ32s16xB")
_CALL = re.compile(rb"[\xe8\xe9].{4}", re.DOTALL)
_LIMIT = 16 * _MIB


def _metadata(src, pos):
    """One block, with a header CRC and a CRC for every 4 KiB segment."""
    need(pos + 13 <= len(src), "Truncated Inno block header")
    crc, length, compressed = struct.unpack_from("<IQB", src, pos)
    need(crc == zlib.crc32(src[pos + 4:pos + 13]), "Inno block header CRC mismatch")
    pos += 13
    end = pos + length
    need(4 < length <= _LIMIT and end <= len(src) and compressed in (0, 1),
         "Invalid Inno block length or compression")
    raw = bytearray()
    while pos < end:
        need(end - pos > 4, "Truncated Inno metadata chunk")
        crc = struct.unpack_from("<I", src, pos)[0]
        chunk = src[pos + 4:min(pos + 4100, end)]
        need(zlib.crc32(chunk) == crc, "Inno metadata CRC mismatch")
        raw.extend(chunk)
        pos += 4 + len(chunk)
    if not compressed:
        return bytes(raw), end
    need(raw[:5] == b"\x5d\x00\x00\x20\x00", "Unsupported Inno header codec")
    codec = lzma.LZMADecompressor(format=lzma.FORMAT_RAW,
                                 filters=[dict(id=lzma.FILTER_LZMA1, dict_size=2 * _MIB)])
    decoded = codec.decompress(raw[5:], max_length=_LIMIT + 1)
    need(len(decoded) <= _LIMIT and codec.eof and not codec.unused_data,
         "Oversized, incomplete or trailing Inno metadata")
    return decoded, end


def _headers(src):
    offset = src.rfind(_HEADER)
    need(src[:2] == b"MZ" and offset > 4 and offset + 117 <= len(src),
         "Expected an Inno Setup 6.7 Windows installer")
    info = src[offset + 64:offset + 117]
    need(zlib.crc32(info[4:]) == struct.unpack_from("<I", info)[0] and info[4] == 0,
         "Corrupt or encrypted Inno installer")
    names, pos = _metadata(src, offset + 117)
    table, _ = _metadata(src, pos)
    need(0 < len(table) <= 65535 * _LOCATION.size and len(table) % _LOCATION.size == 0,
         "Invalid Inno file location table")
    total = 0
    compressed = struct.unpack_from("<Q", table, 32)[0]
    for first, last, stream, start, size, stored, _, flags in _LOCATION.iter_unpack(table):
        need(first == last == stream == 0 and stored == compressed and start == total
             and flags in (0x10, 0x14, 0x15),
             "Expected one solid, contiguous Inno LZMA2 payload")
        total += size
        need(size <= 1024 * _MIB and total <= 4096 * _MIB, "Inno payload exceeds size limits")
    # Locate the single solid stream from its extent, not the first occurrence
    # of the marker (the same bytes may appear in code or compressed data).
    start = offset - compressed - 4
    need(0 < start and compressed > 1 and src[start:start + 4] == b"zlb\x1a",
         "Invalid Inno payload bounds")
    return names, table, start, offset


class _Stream:
    def __init__(self, src, start, stop):
        self.src, self.pos, self.stop = src, start + 5, stop
        prop = src[start + 4]
        need(prop <= 30, "Inno LZMA2 dictionary exceeds 128 MiB")
        size = (2 + (prop & 1)) << ((prop >> 1) + 11)
        self.decoder = lzma.LZMADecompressor(format=lzma.FORMAT_RAW,
                                             filters=[dict(id=lzma.FILTER_LZMA2, dict_size=size)])

    def read(self, size):
        out = bytearray()
        while len(out) < size and not self.decoder.eof:
            data = b""
            if self.decoder.needs_input:
                need(self.pos < self.stop, "Incomplete Inno LZMA2 stream")
                data = self.src[self.pos:min(self.pos + 65536, self.stop)]
                self.pos += len(data)
            out.extend(self.decoder.decompress(data, max_length=size - len(out)))
        return out

    def finish(self):
        need(not self.read(1) and not self.decoder.unused_data and self.pos == self.stop,
             "Unexpected data at end of Inno LZMA2 payload")


def _undo_calls(block, offset):
    """Undo Inno's per-file x86 call transform in the original 64 KiB windows."""
    for match in _CALL.finditer(block):
        end = match.end()
        if block[end - 1] in (0, 255):
            address = (int.from_bytes(block[end - 4:end - 1], "little") - offset - end) & 0xFFFFFF
            if address & 0x800000:
                block[end - 1] ^= 255
            block[end - 4:end - 1] = address.to_bytes(3, "little")


def _copy_file(stream, size, flags, digest, index, out):
    hasher = hashlib.sha256()
    for offset in range(0, size, 65536):
        take = min(65536, size - offset)
        block = stream.read(take)
        need(len(block) == take, f"Truncated Inno file at index {index}")
        if flags & 4:
            _undo_calls(block, offset)
        hasher.update(block)
        if out is not None:
            out.write(block)
    need(hasher.digest() == digest, f"Inno file SHA-256 mismatch at index {index}")


def _paths(folder, mapping, count):
    need(mapping and len(mapping) <= count, "Empty or invalid Inno file selection")
    paths = {}
    seen = set()
    for index, name in mapping.items():
        need(isinstance(index, int) and 0 <= index < count, "Invalid Inno location index")
        path = safe_path(folder, name)
        key = name.casefold()
        need(key not in seen and key != ".emdi-package.json", "Duplicate or reserved Inno filename")
        seen.add(key)
        paths[index] = path
    for name in seen:
        while "/" in name:
            name = name.rsplit("/", 1)[0]
            need(name not in seen, "Inno file and directory name conflict")
    return paths


def unpack(installer: Path, root: Path, mapper):
    """mapper(names: bytes, table: bytes) maps location indexes to POSIX paths."""
    need(root.is_dir() and not root.is_symlink() and not root.is_junction()
         and not any(root.iterdir()), "Inno output must be an empty directory")
    need(installer.is_file() and not installer.is_symlink()
         and 0 < installer.stat().st_size <= 2048 * _MIB, "Invalid Inno installer size or path")
    try:
        with installer.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as src:
            names, table, start, end = _headers(src)
            mapping = mapper(names, table)
            with tempfile.TemporaryDirectory(dir=root, prefix="inno-") as work:
                folder = Path(work)
                paths = _paths(folder, mapping, len(table) // _LOCATION.size)
                stream = _Stream(src, start, end)
                for i, record in enumerate(_LOCATION.iter_unpack(table)):
                    size, digest, flags = record[4], record[6], record[7]
                    if i in paths:
                        paths[i].parent.mkdir(parents=True, exist_ok=True)
                        with paths[i].open("xb") as out:
                            _copy_file(stream, size, flags, digest, i, out)
                    else:
                        _copy_file(stream, size, flags, digest, i, None)
                stream.finish()
                for path in list(folder.iterdir()):
                    path.rename(root / path.name)
    except lzma.LZMAError as exc:
        raise ValueError("Invalid Inno compressed data") from exc


_HOSTS = {
    "simplbuild": "SimplBuild.exe",
    "simplclip": "SimplClip.exe",
    "simplnote": "SimplNote.App.exe",
    "simplpass": "SimplPass.App.exe",
    "simplpdf": "SimplPDF.exe",
    "simplplayer": "SimplPlayer.App.exe",
}

# Tail of Inno's generated uninstaller FileEntry: no data location (-1),
# no external size or attributes, no permissions, uninstaller type 1.
_UNINSTALLER = b"\xff" * 4 + b"\0" * 12 + bytes.fromhex("ffff000800000000000001")
_DONT_COPY = bytes.fromhex("ffff0a0008000000000000")
_SHORTCUT = bytes.fromhex("ffff001002000000000000")
_APP_FLAGS = (bytes.fromhex("ffff000002000000000000"), bytes.fromhex("ffff000002020000000000"))


def _file_entries(names, count):
    # TSetupHeader in 6.7 begins with 43 length-prefixed fields. Its ninth
    # and tenth counts are FileEntries (including the uninstaller) and FileLocations.
    cursor = 0
    for _ in range(43):
        need(cursor + 4 <= len(names), "Truncated Inno header field")
        cursor += 4 + struct.unpack_from("<I", names, cursor)[0]
    need(cursor + 40 <= len(names), "Missing Inno header counts")
    files, locations = struct.unpack_from("<II", names, cursor + 32)
    need(locations == count and count <= files - 1 <= count * 2,
         "Inno file and location counts disagree")
    # Only the contiguous [Files] table is parsed. The Pascal code, shortcuts
    # and uninstall directives can contain unrelated strings like "{app}\...".
    anchor = names.find(_UNINSTALLER, cursor + 40)
    need(anchor >= cursor + 40 + 117 and names[anchor - 117:anchor - 16] == bytes(101)
         and names.find(_UNINSTALLER, anchor + 1) == -1, "Missing or ambiguous Inno file table")
    cursor = anchor + len(_UNINSTALLER)
    for _ in range(files - 1):
        need(cursor + 144 <= len(names), "Truncated Inno file entry")
        source, size = struct.unpack_from("<II", names, cursor)
        end = cursor + 8 + size
        need(not source and 0 < size <= 4096 and size % 2 == 0 and end + 136 <= len(names),
             "External file or invalid Inno destination")
        name = names[cursor + 8:end].decode("utf-16le")
        fields = names[end:end + 136]
        index = struct.unpack_from("<I", fields, 109)[0]
        need(index < count and fields[:93] == bytes(93) and fields[113:125] == bytes(12),
             "Invalid or conditional Inno file entry")
        yield index, name, fields[125:]
        cursor = end + 136


def _app_files(names, table, app):
    count = len(table) // _LOCATION.size
    files, seen = {}, set()
    for index, dest, flags in _file_entries(names, count):
        prefix, sep, path = dest.partition("\\")
        need(sep and prefix in ("{app}", "{tmp}") and path and "/" not in path
             and "{" not in path and "}" not in path and "\0" not in path
             and all(part not in ("", ".", "..") for part in path.split("\\")),
             "Invalid Inno application path")
        path = path.replace("\\", "/")
        # A location may be shared by an installed copy and a temporary setup
        # resource, as for Stop-LiveProviders.ps1. Hash the data exactly once.
        if index not in seen:
            need(index == len(seen), "Out-of-order Inno file location")
            seen.add(index)
        if prefix == "{tmp}":
            need(flags == _DONT_COPY, "Unsupported Inno temporary file")
            continue
        if app == "simplplayer" and flags == _SHORTCUT:
            need(re.fullmatch(r"Assets/SimplPlayer\.Shortcut\.[^/]+\.ico", path),
                 "Unexpected SimplPlayer shortcut asset")
            continue
        need(flags in _APP_FLAGS and index not in files, "Unsupported Inno flags or aliased application file")
        if app == "simplbuild" and path in (".simplbuild-release", "release-manifest.json"):
            continue
        files[index] = path
    need(len(seen) == count, "Unreferenced Inno file locations")
    need(_HOSTS[app] in files.values() and "EmDi.Update.exe" in files.values(),
         f"Installer is missing the {app} host or the EmDi Update client")
    return files


def extract(installer: Path, root: Path, app: str):
    """Extract update payload only. The caller adds the package descriptor."""
    need(app in _HOSTS, f"Unsupported Inno application: {app}")
    unpack(installer, root, lambda names, table: _app_files(names, table, app))
