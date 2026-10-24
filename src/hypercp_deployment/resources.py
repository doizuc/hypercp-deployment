from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import logging
import os
from pathlib import Path
import shutil
import tempfile
from typing import Iterator
from tempfile import NamedTemporaryFile

import requests
from tqdm import tqdm

from hypercp_deployment.config import ProjectPaths, HypercpSourcePaths, driver_src_root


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

            with NamedTemporaryFile(suffix='.tmp', dir=destination.parent, delete=False) as tmp:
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

    with open(lock_path, "a+b", opener=_restricted_opener) as lock:
        fcntl.lockf(lock, fcntl.LOCK_EX)  # Use lockf for compatibility with NFS
        yield


def safe_copy2(src: Path, dst: Path) -> None:
    """
    Copy a file from another partition to a temporary name and then atomically replace the destination.
    It avoids partial reads of another process while the file is being writen.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(suffix='.tmp', dir=dst.parent, delete=False) as tmp:
        tmp_path = Path(tmp.name)

    try:
        shutil.copy2(src, tmp_path)
        os.replace(tmp_path, dst)
        logger.debug(f"Copied {src} to {dst}")
    finally:
        tmp_path.unlink(missing_ok=True)


def ensure_luts(paths: ProjectPaths, hcp_src_paths: HypercpSourcePaths, same_node: bool = True) -> None:
    """
    Ensure that the required lookup tables (LUTs) are present in the HyperCP source code directory.
    If the local and shared source code directories are the same, it will only check the local directory.
    Otherwise, it will download the LUTs to the shared directory and copy them to the local
    Set same_node to True if the directory hcp_src_paths are on a shared storage between nodes.
    """
    # Detect whether the local and shared source code directories are the same
    shared_lut_dir = same_node & (paths.lut_dir == hcp_src_paths.data_dir.absolute())
    for lut in LOOKUP_TABLES:
        local_lut_path = hcp_src_paths.data_dir / lut.filename
        shared_lut_path = paths.lut_dir / lut.filename

        with _cache_lock(local_lut_path.parent / f".{lut.filename}.local.lock"):
            if local_lut_path.exists() and md5_file(local_lut_path) == lut.md5:
                continue

            # Download to shared storage only if needed.
            with _cache_lock(shared_lut_path.parent / f".{lut.filename}.lock"):
                if not shared_lut_path.exists() or md5_file(shared_lut_path) != lut.md5:
                    if not download_lut(shared_lut_path, lut.url, lut.md5):
                        raise RuntimeError(f"Failed to download LUT: {lut.filename}")

            # Copy the shared LUT to this node's local source directory
            if not shared_lut_dir:
                safe_copy2(shared_lut_path, local_lut_path)
                if md5_file(local_lut_path) != lut.md5:
                    raise RuntimeError(f"Invalid local LUT after copying: {lut.filename}")


def ensure_config(paths: ProjectPaths, hcp_src_paths: HypercpSourcePaths) -> None:
    # Ensure the calibrations are present in the source data directory
    src_cfg_cfg_path = hcp_src_paths.cfg_dir / paths.cfg_file.stem
    src_cfg_cfg_path.mkdir(parents=True, exist_ok=True)
    for f in paths.cal_files:
        src_cal_file = src_cfg_cfg_path / f.name
        with _cache_lock(src_cfg_cfg_path / f".{f.name}.lock"):
            if not src_cal_file.exists() or sha256_file(src_cal_file) != sha256_file(f):
                safe_copy2(f, src_cal_file)
    # Ensure the configuration and seabass header files are present in the source data directory
    for f in (paths.cfg_file, paths.cfg_file.with_suffix('.hdr')):
        src_cfg_file = hcp_src_paths.cfg_dir / f.name
        with _cache_lock(src_cfg_file.parent / f".{f.name}.lock"):
            if not src_cfg_file.exists() or sha256_file(src_cfg_file) != sha256_file(f):
                safe_copy2(f, src_cfg_file)


def ensure_fid_rad_db(paths: ProjectPaths, hcp_src_paths: HypercpSourcePaths) -> None:
    # Ensure the FidRadDB files are present in the source data directory
    for f in paths.fid_rad_db_files:
        if 'SAM' in f.name:
            manufacturer_dir = 'TriOS'
        elif 'SeaBird' in f.name:
            manufacturer_dir = 'SeaBird'
        elif 'DALEC' in f.name:
            manufacturer_dir = 'DALEC'
        else:
            raise ValueError(f"Unknown manufacturer for FidRadDB file: {f.name}")
        src_fid_rad_file = hcp_src_paths.fid_rad_db_dir / manufacturer_dir / f.name
        src_fid_rad_file.parent.mkdir(parents=True, exist_ok=True)
        with _cache_lock(src_fid_rad_file.parent / f".{f.name}.lock"):
            if not src_fid_rad_file.exists() or sha256_file(src_fid_rad_file) != sha256_file(f):
                safe_copy2(f, src_fid_rad_file)
