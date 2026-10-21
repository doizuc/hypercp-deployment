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
import shutil
import tempfile
from typing import BinaryIO, Iterator, Sequence
from urllib.request import urlopen
import uuid
from tempfile import NamedTemporaryFile

import requests
from tqdm import tqdm


from hypercp_deployment.config import ProjectPaths, load_paths

logger = logging.getLogger(__name__)


_COPY_CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class LookupTable:
    filename: str
    url: str
    md5: str


LOOKUP_TABLES = (
    LookupTable(
        filename="Zhang_rho_db_expanded.mat",
        url="https://oceancolor.gsfc.nasa.gov/fileshare/dirk_aurin/Zhang_rho_db_expanded.mat",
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

def download_lut(destination, url, expected_hash):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        # Download in temporary file to avoid partial downloads
        with requests.get(url, stream=True, timeout=(10, 60)) as response:
            response.raise_for_status()
            size = response.headers.get("Content-Length")
            size = int(size) if size and size.isdecimal() else None

            with NamedTemporaryFile(dir=destination.parent, delete=False) as tmp:
                temporary_path = Path(tmp.name)

                with tqdm(total=size or None, unit="B", unit_scale=True,
                          desc=destination.name) as progress:
                    for chunk in response.iter_content(chunk_size=_COPY_CHUNK_SIZE):
                        tmp.write(chunk)
                        progress.update(len(chunk))

        # Verify checksum
        if md5_file(temporary_path) != expected_hash:
            raise ValueError(f"Checksum mismatch: {destination.name}")
        os.replace(temporary_path, destination)
        temporary_path = None
        logger.debug(f"Download verified: {destination.name}")
        return True
    except (requests.RequestException, OSError, ValueError) as err:
        logger.critical(f"Download failed: {err}")
        logger.critical(f"Manual download: {url}")
        return False
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def md5_file(path: Path) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as stream:
        while chunk := stream.read(_COPY_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(_COPY_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


@contextmanager
def _cache_lock(lock_path: Path) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    def _restricted_opener(path, flags):
        return os.open(path, flags, 0o600)

    with lock_path.open("a+b", opener=_restricted_opener) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def safe_copy2(src: Path, dst: Path) -> None:
    """
    Copy a file from another partition to a temporary name and then atomically replace the destination.
    It avoids partial reads of another process while the file is being writen.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(dir=dst.parent, delete=False) as tmp:
        tmp_path = Path(tmp.name)

    try:
        shutil.copy2(src, tmp_path)
        os.replace(tmp_path, dst)
    finally:
        tmp_path.unlink(missing_ok=True)


def ensure_luts(paths: ProjectPaths | None = None, local_src: bool = False) -> dict[str, Path]:
    paths = paths or load_paths()
    # Detect if the source code is local or shared
    local_src = paths.src_data_dir == paths.shared_src_data_dir
    # Lock to prevent multiple workers from downloading/copying the same LUT simultaneously
    with (_cache_lock(paths.src_data_dir / f".lut.lock")):
        for lut in LOOKUP_TABLES:
            lut_path = paths.src_data_dir / lut.filename
            if not lut_path.exists() or md5_file(lut_path) != lut.md5:
                if local_src:  # Local source (e.g., node-local storage)
                    # Check if the LUT exists in the shared source and has the correct MD5
                    shared_lut_path = paths.shared_src_data_dir / lut.filename
                    with _cache_lock(paths.shared_src_data_dir / f".{lut.filename}.lock"):
                        if not shared_lut_path.exists() or md5_file(shared_lut_path) != lut.md5:
                            download_lut(shared_lut_path, lut.url, lut.md5)
                        # Copy LUT from shared source to local source (through temporary file to avoid reads of partial writes)
                        safe_copy2(shared_lut_path, lut_path)
                else:  # Shared source (e.g., NFS shared storage)
                    download_lut(paths.src_data_dir / lut.filename, lut.url, lut.md5)


def ensure_config_cals(paths: ProjectPaths | None = None) -> None:
    paths = paths or load_paths()
    # Ensure the configuration file is present in the source data directory
    src_cfg_path = paths.src_cfg_dir / paths.cfg_file.stem
    src_cfg_path.mkdir(parents=True, exist_ok=True)
    for f in paths.cal_files:
        src_cal_file = src_cfg_path / f.name
        with _cache_lock(src_cfg_path / f".{f.name}.lock"):
            if not (src_cal_file).exists() or sha256_file(src_cal_file) != sha256_file(f):
                safe_copy2(f, src_cal_file)


def ensure_fid_rad_db(paths: ProjectPaths | None = None) -> None:
    paths = paths or load_paths()
    # Ensure the FidRadDB files are present in the source data directory
    src_fid_rad_db_dir = paths.src_fid_rad_db_dir
    src_fid_rad_db_dir.mkdir(parents=True, exist_ok=True)
    for f in paths.fid_rad_db_files:
        if 'SAM' in f.name:
            manufacturer_dir = 'TriOS'
        elif 'SeaBird' in f.name:
            manufacturer_dir = 'SeaBird'
        elif 'DALEC' in f.name:
            manufacturer_dir = 'DALEC'
        else:
            raise ValueError(f"Unknown manufacturer for FidRadDB file: {f.name}")
        src_fid_rad_file = src_fid_rad_db_dir / manufacturer_dir / f.name
        src_fid_rad_db_dir.parent.mkdir(parents=True, exist_ok=True)
        with _cache_lock(src_fid_rad_file.parent / f".{f.name}.lock"):
            if not (src_fid_rad_file).exists() or sha256_file(src_fid_rad_file) != sha256_file(f):
                safe_copy2(f, src_fid_rad_file)
