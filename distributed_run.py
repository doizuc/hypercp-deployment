from datetime import datetime, timezone
import logging
import lzma
from pathlib import Path
import shutil
import os
import sys
import tempfile
import traceback
from typing import Optional, List, Callable

import ray
try:
    from tqdm import tqdm
except ImportError:
    tqdm = None

# Add hypercp to sys.path
hypercp_path = Path(__file__).parent / 'hypercp'
if str(hypercp_path) not in sys.path:
    sys.path.append(str(hypercp_path))
from hypercp.Main import Command


logger = logging.getLogger(__name__)

# Path to Shared NFS storage (must be accessible on by every worker)
root_shared = Path(os.environ.get('PATH_TO_SHARED', Path(__file__).parent / 'shared_data'))
path_to_cfg = Path(os.environ.get('PATH_TO_ANC', root_shared / 'configurations'))
path_to_cal = Path(os.environ.get('PATH_TO_CAL', root_shared / 'characterizations'))
path_to_raw = Path(os.environ.get('PATH_TO_RAW', root_shared / 'raw'))
path_to_anc = Path(os.environ.get('PATH_TO_ANC', root_shared / 'ancillaries'))
path_to_out = Path(os.environ.get('PATH_TO_OUT', root_shared / 'hypercp_out'))
path_to_sub = Path(os.environ.get('PATH_TO_SUB', root_shared / 'submitted'))

# Local Node Working Directory
root_local = Path(os.environ.get('PATH_TO_LOCAL', Path(__file__).parent / 'local_data'))
path_to_wk = Path(os.environ.get('PATH_TO_WK', root_local / 'wk'))


def deployment_dirname(deployment_id: int) -> str:
    return f"{deployment_id:03d}"


class FilenameConvention:
    RAW_COMPRESSED_EXT = '.mlb.xz'
    RAW_UNCOMPRESSED_EXT = '.mlb'

    def __init__(self, raw_filename: Path):
        self._raw_filename = raw_filename
        self._dirname = raw_filename.parent
        self._base_name = raw_filename.name.strip(FilenameConvention.RAW_COMPRESSED_EXT)
        foo = self._base_name.split('_')
        self._deployment_id = int(self._dirname.name)
        self._instrument = foo[0]
        self._date = foo[1]
        self._time = foo[2]

    @property
    def deployment_id(self):
        return self._deployment_id

    @property
    def deployment_dirname(self):
        return deployment_dirname(self._deployment_id)

    @property
    def date(self):
        return self._date

    @property
    def time(self):
        return self._time

    @property
    def datetime(self):
        return datetime.strptime(f"{self._date}_{self._time}", "%Y%m%d_%H%M%S").replace(tzinfo=timezone.utc)

    @property
    def raw_path(self) -> Path:
        return self._raw_filename

    @property
    def raw_filename(self):
        return self._raw_filename.name

    @property
    def raw_uncompressed_filename(self):
        return self._raw_filename.stem

    @property
    def l1bqc_report_filereg(self):
        return f'*{self._date}_{self._time}_L1BQC.pdf'

    @property
    def l1bqc_fail_report_filereg(self):
        return f'*{self._date}_{self._time}_L1BQC_fail.pdf'

    @property
    def l2_report_filereg(self):
        return f'*{self._date}_{self._time}_L2.pdf'

    @property
    def l2_fail_report_filereg(self):
        return f'*{self._date}_{self._time}_L2_fail.pdf'

    @property
    def l2_filereg(self):
        return f'*{self._date}_{self._time}_L2.hdf'

    @property
    def l2_sb_filereg(self):
        return f'*{self._date}_{self._time}_L2_*.sb'


def is_processed(f: FilenameConvention) -> bool:
    """
    Check if the given file has already been processed by looking for the corresponding L2 file or fail reports.
    """
    return (
        # Already submitted to SeaBASS
            any(path_to_sub.rglob(f.l2_filereg)) or
            any(path_to_sub.rglob(f.l1bqc_fail_report_filereg)) or
            any(path_to_sub.rglob(f.l2_fail_report_filereg)) or
            # In current output directories
            any((path_to_out / f.deployment_dirname / 'L2').glob(f.l2_filereg)) or
            any((path_to_out / f.deployment_dirname / 'Reports').glob(f.l1bqc_fail_report_filereg)) or
            any((path_to_out / f.deployment_dirname / 'Reports').glob(f.l2_fail_report_filereg))
    )


def get_anc(f: FilenameConvention) -> Optional[Path]:
    """
    Get the ancillary file corresponding to the given raw file and deployment ID.
    Only support single ancillary file for deployment_id or one ancillary file per day.

    Make symbolic links for deployment_id under path_to_anc to the actual site-specific ancillary files.
    """
    path_to_dep_anc = path_to_anc / f.deployment_dirname
    files = [f for f in path_to_dep_anc.iterdir() if f.is_file() and f.name.endswith('.sb')]
    if len(files) == 0:
        return
    elif len(files) == 1:
        return files[0]
    else:  # One ancillary file per day
        files = sorted(list(path_to_dep_anc.glob(f"*_Ancillary_{f.date}.sb")))
        if not files:
            logger.info(f"No ancillary file found for deployment {f.deployment_id:d} on {f.date}")
            return
        elif len(files) > 1:
            logger.warning(f"Multiple ancillary files found deployment {f.deployment_id:d} on {f.date}")
        return files[0]


def get_cfg(deployment_dirname: str) -> Optional[Path]:
    """
    Get the configuration file corresponding to the given deployment ID.
    Only support single configuration file for deployment_id.
    """
    path = path_to_cfg / deployment_dirname
    files = sorted(list(path.glob(f"*.cfg")))
    if not files:
        logger.critical(f"No configuration file found for deployment {deployment_dirname}")
        return
    elif len(files) > 1:
        logger.warning(f"Multiple configuration files found for deployment {deployment_dirname}")
    return files[0]


def uncompress_raw_file(f: FilenameConvention) -> Optional[Path]:
    """
    Uncompress the given raw file to the working directory under L0
    Returns the path to the unzipped file.
    """
    uncompressed_filename = path_to_wk / f.deployment_dirname / 'L0' / f.raw_uncompressed_filename
    temporary_filename = None
    try:
        with tempfile.NamedTemporaryFile(
                mode='wb',
                dir=uncompressed_filename.parent,
                prefix=f'.{uncompressed_filename.name}.',
                suffix='.tmp',
                delete=False,
        ) as fout:
            temporary_filename = Path(fout.name)
            with lzma.open(f.raw_path, 'rb') as fin:
                shutil.copyfileobj(fin, fout.file)
        temporary_filename.replace(uncompressed_filename)
        return uncompressed_filename
    except (EOFError, lzma.LZMAError) as e:
        logger.critical(f"Error processing {f.raw_filename}: {e}")
        return
    finally:
        if temporary_filename is not None:
            temporary_filename.unlink(missing_ok=True)


def copy_results_to_shared_storage(f: FilenameConvention):
    """
    Move output files to shared storage.
    """
    # Move L2 file
    l2_files = list((path_to_wk / 'L2' / 'SeaBASS').glob(f.l2_filereg))
    for sb_file in l2_files:
        dest_dir = path_to_out / f.deployment_dirname / 'L2'
        dest_dir.mkdir(parents=True, exist_ok=True)
        shutil.move(str(sb_file), str(dest_dir / sb_file.name))
    # Move L2 SeaBASS file
    l2_sb_files = list((path_to_wk / 'L2' / 'SeaBASS').glob(f.l2_sb_filereg))
    for sb_file in l2_sb_files:
        dest_dir = path_to_out / f.deployment_dirname / 'L2' / 'SeaBASS'
        dest_dir.mkdir(parents=True, exist_ok=True)
        shutil.move(str(sb_file), str(dest_dir / sb_file.name))
    # Move L1BQC, L2 succes and fail reports
    l1bqc_fail_report = (
        list((path_to_wk / f.deployment_dirname / 'Reports').glob(f.l1bqc_fail_report_filereg)) +
        list((path_to_wk / f.deployment_dirname / 'Reports').glob(f.l2_fail_report_filereg)) +
        list((path_to_wk / f.deployment_dirname / 'Reports').glob(f.l1bqc_fail_report_filereg)) +
        list((path_to_wk / f.deployment_dirname / 'Reports').glob(f.l2_fail_report_filereg))
    )
    for sb_file in l1bqc_fail_report:
        dest_dir = path_to_out / f.deployment_dirname  / 'Reports'
        dest_dir.mkdir(parents=True, exist_ok=True)
        shutil.move(str(sb_file), str(dest_dir / sb_file.name))


@ray.remote
def process_file(raw_file: Path) -> str:
    """
    Process a single raw file using the HyperCP command.

    Returns a string indicating success or failure.
    """
    f = FilenameConvention(raw_file)
    # Unzip raw file
    uncompressed_file = uncompress_raw_file(f)
    if uncompressed_file is None:
        return 'Failed to uncompress raw file'
    # Get configuration file
    cfg_file = get_cfg(f.deployment_dirname)
    if cfg_file is None:
        return 'Failed to get configuration file'
    # Get ancillary file (optional)
    anc_file = get_anc(f)
    # Run HyperCP
    os.chdir(Path(__file__) / 'hypercp')  # Need to switch to root as path in Config files are relative
    local_out = path_to_wk / f.deployment_dirname
    local_out.mkdir(parents=True, exist_ok=True)
    try:
        Command(cfg_file, 'RAW', uncompressed_file, local_out, 'L2', anc_file, processMultiLevel=True)
    except Exception as e:
        logger.critical("#################################")
        logger.critical(f"Error processing {raw_file.name}: {e}")
        logger.debug(traceback.format_exc())
        return f'Failed to process file: {e}\n\n{traceback.format_exc()}'
    # Move output files to shared storage
    copy_results_to_shared_storage(f)
    return 'Success'


def clean_up_shared_out(deployment_id: int):
    """
    Clean up shared output directory for the given deployment ID.
    """
    deployment_dir = path_to_out / deployment_dirname(deployment_id)
    if deployment_dir.exists():
        shutil.rmtree(deployment_dir)
        logger.info(f"Cleaned up shared output directory: {deployment_dir}")


def _run_with_ray(fun, inputs, address, max_in_flight, **init_kwargs):
    # Initialize Ray
    started_ray = False
    if not ray.is_initialized():
        print(f"Connecting to Ray cluster at {address}")
        ray.init(address=address, **(init_kwargs or {}))
        started_ray = True

    # Run tasks in parallel, writing completed chunks to LUT as they finish to avoid keeping everything in memory
    pbar = tqdm(total=len(inputs), desc="HCP", unit="runs", smoothing=0) if tqdm else None
    results = []
    try:
        pending = []
        for i in inputs:
            pending.append(fun.remote(i))
            if max_in_flight and len(pending) >= max_in_flight:
                done, pending = ray.wait(pending, num_returns=1)
                results.append(ray.get(done[0]))
                if pbar:
                    pbar.update(1)
        while pending:
            done, pending = ray.wait(pending, num_returns=1)
            results.append(ray.get(done[0]))
            if pbar:
                pbar.update(1)
    finally:
        if pbar:
            pbar.close()
        if started_ray:
            ray.shutdown()


def process_deployment(deployment_id, force=False, start_date=None, end_date=None,
                       ray_address=None, ray_max_in_flight=10, ray_init_kwargs=None):
    # Clean up shared output directory if force is True
    if force:
        logger.info(f"Force processing deployment {deployment_id}")
        clean_up_shared_out(deployment_id)
    # Get list of files to process
    raw_files = sorted((path_to_raw / deployment_dirname(deployment_id)).glob(f"*.{FilenameConvention.RAW_COMPRESSED_EXT}"))
    # Filter out already processed files
    if not force:
        raw_files = [f for f in raw_files if not is_processed(FilenameConvention(f))]
    # Filter date range
    if start_date is not None:
        raw_files = [f for f in raw_files if FilenameConvention(f).datetime >= start_date]
    if end_date is not None:
        raw_files = [f for f in raw_files if FilenameConvention(f).datetime <= end_date]
    # Use ray to distribute processing of files across nodes
    _run_with_ray(process_file, raw_files, ray_address, ray_max_in_flight, **(ray_init_kwargs or {}))


def process_multiple_deployments(deployment_list: List[int], force=False, start_date=None, end_date=None,
                                 ray_address=None, ray_max_in_flight=10, ray_init_kwargs=None):
    for deployment in deployment_list:
        process_deployment(deployment, force=force, start_date=start_date, end_date=end_date,
                           ray_address=ray_address, ray_max_in_flight=ray_max_in_flight, ray_init_kwargs=ray_init_kwargs)


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description="Distributed processing of HyperCP using Ray.")
    parser.add_argument('deployments', type=int, nargs='+', help="List of deployment IDs to process.")
    parser.add_argument('--force', action='store_true', help="Force reprocessing of deployments (clean up shared output).")
    parser.add_argument('--start-date', type=lambda s: datetime.strptime(s, '%Y-%m-%d'), help="Start date for filtering files (YYYY-MM-DD).")
    parser.add_argument('--end-date', type=lambda s: datetime.strptime(s, '%Y-%m-%d'), help="End date for filtering files (YYYY-MM-DD).")
    parser.add_argument('--ray-address', type=str, default=None, help="Ray cluster address (default: None for local).")
    parser.add_argument('--ray-max-in-flight', type=int, default=100, help="Max number of submitted tasks kept in flight (default: 10).")
    # parser.add_argument('--ray-init-kwargs', type=str, default=None, help="Ray initialization kwargs (default: None).")
    args = parser.parse_args()

    process_multiple_deployments(args.deployments, force=args.force, start_date=args.start_date, end_date=args.end_date,
                                 ray_address=args.ray_address, ray_max_in_flight=args.ray_max_in_flight)
