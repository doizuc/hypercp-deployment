"""Verified, node-local caching for HyperCP's Zhang lookup tables."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import json
import logging
import os
from pathlib import Path
import tempfile
from typing import BinaryIO, Iterator, Sequence
from urllib.request import urlopen
import uuid

from hypercp_deployment.config import ProjectPaths, load_paths

logger = logging.getLogger(__name__)

MANIFEST_NAME = "manifest.json"
MANIFEST_VERSION = 1
_COPY_CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class LookupTable:
    filename: str
    url: str
    md5: str


LOOKUP_TABLES = (
    LookupTable(
        filename="Zhang_rho_db_expanded.mat",
        url=(
            "https://oceancolor.gsfc.nasa.gov/fileshare/dirk_aurin/"
            "Zhang_rho_db_expanded.mat"
        ),
        md5="e4c155f8ce92dcfa012a450a56b64e28",
    ),
    LookupTable(
        filename="Z17_LUT_40.nc",
        url="https://oceancolor.gsfc.nasa.gov/fileshare/dirk_aurin/Z17_LUT_40.nc",
        md5="d9197436125f97c3bd8f00c6ee0185be",
    ),
    LookupTable(
        filename="Z17_LUT_30.nc",
        url="https://oceancolor.gsfc.nasa.gov/fileshare/dirk_aurin/Z17_LUT_30.nc",
        md5="988cc08446dd00d689280397f2faa672",
    ),
)


class LookupTableError(RuntimeError):
    """Lookup-table content is missing, invalid, or unsafe to replace."""


def _md5_file(path: Path) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as stream:
        while chunk := stream.read(_COPY_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


@contextmanager
def _cache_lock(lock_path: Path) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def _empty_manifest() -> dict:
    return {"manifest_version": MANIFEST_VERSION, "resources": {}}


def _read_manifest(path: Path) -> dict:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _empty_manifest()
    except json.JSONDecodeError as error:
        logger.warning("Ignoring invalid lookup-table manifest %s: %s", path, error)
        return _empty_manifest()

    if (
        not isinstance(manifest, dict)
        or manifest.get("manifest_version") != MANIFEST_VERSION
        or not isinstance(manifest.get("resources"), dict)
    ):
        logger.warning("Ignoring unsupported lookup-table manifest %s", path)
        return _empty_manifest()
    return manifest


def _manifest_entry(resource: LookupTable, path: Path) -> dict:
    stat = path.stat()
    return {
        "version": resource.md5,
        "md5": resource.md5,
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "url": resource.url,
    }


def _is_valid_cached_file(
    resource: LookupTable, path: Path, entry: object
) -> tuple[bool, dict | None]:
    if not path.is_file():
        return False, None

    stat = path.stat()
    if (
        isinstance(entry, dict)
        and entry.get("version") == resource.md5
        and entry.get("md5") == resource.md5
        and entry.get("size") == stat.st_size
        and entry.get("mtime_ns") == stat.st_mtime_ns
    ):
        return True, entry

    if _md5_file(path) != resource.md5:
        return False, None
    return True, _manifest_entry(resource, path)


def _stream_to_cache(
    source: BinaryIO, resource: LookupTable, destination: Path
) -> dict:
    temporary_path: Path | None = None
    digest = hashlib.md5(usedforsecurity=False)
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".part",
            delete=False,
        ) as output:
            temporary_path = Path(output.name)
            while chunk := source.read(_COPY_CHUNK_SIZE):
                output.write(chunk)
                digest.update(chunk)
            output.flush()
            os.fsync(output.fileno())

        if digest.hexdigest() != resource.md5:
            raise LookupTableError(
                f"Checksum mismatch for {resource.filename}; "
                f"expected MD5 {resource.md5}, got {digest.hexdigest()}"
            )
        if temporary_path is None:
            raise RuntimeError("Lookup-table download did not create a temporary file")
        os.replace(temporary_path, destination)
        temporary_path = None
        return _manifest_entry(resource, destination)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _copy_verified_source(
    resource: LookupTable, source_path: Path, destination: Path
) -> dict:
    logger.info("Seeding node-local cache for %s from %s", resource.filename, source_path)
    with source_path.open("rb") as source:
        return _stream_to_cache(source, resource, destination)


def _download_resource(resource: LookupTable, destination: Path) -> dict:
    logger.info(
        "Downloading HyperCP lookup table %s from %s",
        resource.filename,
        resource.url,
    )
    with urlopen(resource.url, timeout=60) as source:
        return _stream_to_cache(source, resource, destination)


def _find_valid_source(
    resource: LookupTable, paths: ProjectPaths, destination: Path
) -> Path | None:
    candidates = (
        paths.shared_lookup_table_dir / resource.filename,
        paths.hypercp_source_dir / "Data" / resource.filename,
    )
    for candidate in candidates:
        if candidate == destination or not candidate.is_file():
            continue
        if _md5_file(candidate) == resource.md5:
            return candidate
        logger.warning(
            "Ignoring invalid copy of %s at %s", resource.filename, candidate
        )
    return None


def _write_manifest(path: Path, manifest: dict) -> None:
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as output:
            temporary_path = Path(output.name)
            json.dump(manifest, output, indent=2, sort_keys=True)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        if temporary_path is None:
            raise RuntimeError("Lookup-table manifest temporary file was not created")
        os.replace(temporary_path, path)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _install_hypercp_link(
    resource: LookupTable, cached_path: Path, data_dir: Path
) -> None:
    target = data_dir / resource.filename
    if target.is_symlink():
        if target.resolve(strict=False) == cached_path.resolve():
            return
        if target.is_file() and _md5_file(target) == resource.md5:
            return
        raise LookupTableError(
            f"Refusing to replace existing HyperCP lookup-table symlink: {target}"
        )
    if target.exists():
        if target.is_file() and _md5_file(target) == resource.md5:
            return
        raise LookupTableError(
            f"Existing HyperCP lookup table is invalid; preserving it at {target}"
        )

    temporary_link = target.with_name(
        f".{target.name}.{uuid.uuid4().hex}.link"
    )
    try:
        os.symlink(cached_path, temporary_link)
        os.replace(temporary_link, target)
    finally:
        temporary_link.unlink(missing_ok=True)


def ensure_lookup_tables(
    paths: ProjectPaths | None = None,
    resources: Sequence[LookupTable] = LOOKUP_TABLES,
) -> dict[str, Path]:
    """Verify/cache the three HyperCP tables and expose them beneath HyperCP/Data."""
    paths = paths or load_paths()
    data_dir = paths.hypercp_source_dir / "Data"
    if not data_dir.is_dir():
        raise FileNotFoundError(f"HyperCP data directory not found: {data_dir}")

    cache_dir = paths.node_local_lookup_cache_dir
    cache_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = cache_dir / MANIFEST_NAME
    lock_path = cache_dir / ".lookup-tables.lock"
    cached_paths: dict[str, Path] = {}

    with _cache_lock(lock_path):
        manifest = _read_manifest(manifest_path)
        manifest_resources = manifest["resources"]
        for resource in resources:
            if Path(resource.filename).name != resource.filename:
                raise ValueError(f"Invalid lookup-table filename: {resource.filename!r}")

            cached_path = cache_dir / resource.filename
            valid, entry = _is_valid_cached_file(
                resource, cached_path, manifest_resources.get(resource.filename)
            )
            if valid:
                manifest_resources[resource.filename] = entry
            else:
                source_path = _find_valid_source(resource, paths, cached_path)
                if source_path is not None:
                    entry = _copy_verified_source(resource, source_path, cached_path)
                else:
                    entry = _download_resource(resource, cached_path)
                manifest_resources[resource.filename] = entry
            cached_paths[resource.filename] = cached_path

        _write_manifest(manifest_path, manifest)
        for resource in resources:
            _install_hypercp_link(
                resource, cached_paths[resource.filename], data_dir
            )

    return cached_paths
