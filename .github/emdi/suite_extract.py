"""Extract EmDiTech's three installed modules from its unified Inno Setup bundle."""

import json
from pathlib import Path
import re
import struct
from tempfile import TemporaryDirectory

from common import need, safe_path
import suite_package

_BUNDLE = "{tmp}\\bundle\\"
_PREFIX = _BUNDLE.encode("utf-16le")
_NATIVE = "EmDiTech/manifest.json"
_LOCATION_BYTES = 89
_ENTRY_BYTES = 144  # Inno 6.7 unified.iss, including the destination length field.
_LOCATION_OFFSET = 109  # From the end of the UTF-16 destination.


def _destinations(names: bytes, table: bytes, root: Path) -> dict[int, str]:
    count, residue = divmod(len(table), _LOCATION_BYTES)
    need(not residue and 0 < count <= 11999, "Invalid EmDiTech file table size")
    paths = {}
    seen = set()
    sizes = {}
    expected = None
    for hit in re.finditer(re.escape(_PREFIX), names):
        pos = hit.start()
        need(pos >= 4, "Missing Inno destination length")
        length = struct.unpack_from("<I", names, pos - 4)[0]
        # The Pascal code embeds a wildcard in UTF-16 code units. Stored file
        # destinations are length-prefixed in bytes and form a contiguous run.
        if length == len(_BUNDLE) + 1 and names.startswith(_PREFIX + b"*\0", pos):
            continue
        need(expected is None or pos == expected, "Noncontiguous EmDiTech file table")
        end = pos + length
        expected = end + _ENTRY_BYTES
        need(len(_PREFIX) < length <= 2048 and length % 2 == 0 and
             expected - 4 <= len(names), "Malformed EmDiTech destination")
        raw = names[pos + len(_PREFIX):end].decode("utf-16le")
        need("/" not in raw, "Mixed separators in EmDiTech file table")
        name = raw.replace("\\", "/")
        need(name.partition("/")[0] in suite_package.parts and "/" in name,
             "Unexpected EmDiTech module")
        safe_path(root, name)
        index = struct.unpack_from("<I", names, end + _LOCATION_OFFSET)[0]
        need(index < count and index not in paths, "Invalid or repeated Inno file index")
        need(name.casefold() not in seen, "Duplicate EmDiTech destination")
        seen.add(name.casefold())
        paths[index] = name
        sizes[name] = struct.unpack_from("<Q", table, index * _LOCATION_BYTES + 24)[0]

    need(len(paths) == count, "Inno file table is not a complete EmDiTech bundle")
    need(suite_package.must <= sizes.keys(), "Missing required EmDiTech module files")
    need(0 < sizes.get(suite_package.manifest, 0) < 4 * 1024**2 and
         0 < sizes[_NATIVE] < 16 * 1024**2, "Missing or oversized EmDiTech manifests")
    return paths


def _json(path: Path) -> dict:
    def unique(pairs):
        obj = dict(pairs)
        need(len(pairs) == len(obj), "Repeated field in EmDiTech manifest")
        return obj

    doc = json.loads(path.read_bytes(), object_pairs_hook=unique)
    need(type(doc) is dict, "Invalid EmDiTech manifest")
    return doc


def _verify(root: Path, files: dict[str, Path]) -> None:
    try:
        package = _json(files[suite_package.manifest])
        native = _json(files[_NATIVE])
        need(all(type(v) is int for v in (package["schema"], package["protocol"],
                 native["schema"], native["localServerProtocol"])), "Invalid protocol type")
        meta = {"id": "emditech", "kind": "installed", "architecture": "x64",
                "version": package["components"]["EmDiTech"]["version"]}
        sizes = {name: path.stat().st_size for name, path in files.items()
                 if name != suite_package.manifest}
        # Only names prevalidated from Inno may be opened by a JSON reference.
        suite_package.validate(package, meta, sizes, lambda n: files[n].open("rb"))
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise ValueError("Invalid EmDiTech module manifest, dependency or file hash") from exc


def extract(installer: Path, root: Path, app: str) -> None:
    """Materialize only validated payload files. Never launch the installer."""
    need(app == "emditech", "Expected an EmDiTech installer")
    need(root.is_dir() and not root.is_symlink() and not root.is_junction()
         and not any(root.iterdir()), "Expected an empty EmDiTech output directory")
    from inno import unpack

    with TemporaryDirectory(dir=root, prefix="suite-") as tmp:
        stage = Path(tmp)
        files = {}

        def mapper(names: bytes, table: bytes) -> dict[int, str]:
            paths = _destinations(names, table, stage)
            files.update((name, stage / name) for name in paths.values())
            return paths

        unpack(installer, stage, mapper)
        _verify(stage, files)
        for part in sorted(suite_package.parts):
            (stage / part).rename(root / part)
