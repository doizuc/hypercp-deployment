from contextlib import nullcontext, redirect_stderr, redirect_stdout
from datetime import datetime, timezone, timedelta
import lzma
import logging
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import traceback

sys.path.insert(0, str(Path(__file__).absolute().parents[2] / "hypercp"))  # Required by HyperCP to find its modules.


from hypercp_deployment.config import ProjectPaths

logger = logging.getLogger(__name__)


class FilenameConvention:
    RAW_COMPRESSED_EXT = ".mlb.xz"
    RAW_UNCOMPRESSED_EXT = ".mlb"

    def __init__(self, raw_filename: Path):
        self._raw_file = Path(raw_filename).absolute()
        if not self._raw_file.name.endswith(self.RAW_COMPRESSED_EXT):
            raise ValueError(
                f"Expected a {self.RAW_COMPRESSED_EXT} file: {self._raw_file}"
            )

        base_name = self._raw_file.name[: -len(self.RAW_COMPRESSED_EXT)]
        parts = base_name.split("_")
        if len(parts) < 3:
            raise ValueError(f"Unexpected raw filename: {self._raw_file.name}")

        self._instrument, self._date, self._time = parts[:3]
        self.deployment_dir_name = self._raw_file.parent.name

    @property
    def date(self) -> str:
        return self._date

    @property
    def time(self) -> str:
        return self._time

    @property
    def datetime(self) -> datetime:
        return datetime.strptime(f"{self._date}_{self._time}", "%Y%m%d_%H%M%S").replace(tzinfo=timezone.utc)

    @property
    def raw_path(self) -> Path:
        return self._raw_file

    @property
    def raw_filename(self) -> str:
        return self._raw_file.name

    @property
    def raw_uncompressed_filename(self) -> str:
        return self._raw_file.name[: -len(".xz")]

    @property
    def l1bqc_report_filereg(self) -> str:
        return f"*{self._date}_{self._time}_L1BQC.pdf"

    @property
    def l1bqc_fail_report_filereg(self) -> str:
        return f"*{self._date}_{self._time}_L1BQC_fail.pdf"

    @property
    def l2_report_filereg(self) -> str:
        return f"*{self._date}_{self._time}_L2.pdf"

    @property
    def l2_fail_report_filereg(self) -> str:
        return f"*{self._date}_{self._time}_L2_fail.pdf"

    @property
    def l2_filereg(self) -> str:
        return f"*{self._date}_{self._time}_L2.hdf"

    # @property
    # def l2_sb_filereg(self) -> str:
    #     warn('The l2_sb_filereg property return incorrect values.')
    #     return f"*{self._date}_{self._time}_L2_*.sb"

def find_seabass_files(directory: Path, raw_file_name: str, time_window: timedelta = timedelta(hours=2), expect_one_match=False) -> list[Path]:
    if time_window < timedelta(0):
        raise ValueError("time_window must be nonnegative")

    source_name = Path(raw_file_name).name.removesuffix(".xz")
    source_match = re.search(r"(?:^|_)(\d{8})_(\d{6})(?:_|\.)", source_name)
    if source_match is None:
        raise ValueError(f"No timestamp in data_file_name: {raw_file_name}")

    source_time = datetime.strptime("".join(source_match.groups()), "%Y%m%d%H%M%S")

    try:
        candidates = Path(directory).glob("*_L2_*.sb")
        matches = []
        for candidate in candidates:
            name_match = re.search(r"_(\d{8})_(\d{6})_L2_", candidate.name)
            if name_match is None:
                continue

            try:
                file_time = datetime.strptime("".join(name_match.groups()), "%Y%m%d%H%M%S")
                if abs(file_time - source_time) > time_window:
                    continue
                with candidate.open(encoding="utf-8") as file:
                    for line in file:
                        if line.startswith("/original_file_name="):
                            original_names = line.partition("=")[2].strip().split(",")
                            if any(Path(name.strip()).name == source_name for name in original_names):
                                if expect_one_match:
                                    return candidate
                                matches.append(candidate)
                                break
                        elif line.strip() == "/end_header":
                            break
            except (OSError, UnicodeError, ValueError):
                continue

        return sorted(matches)
    except OSError:
        return []


def discover_raw_files(paths: ProjectPaths) -> list[Path]:
    deployment_dir = paths.raw_dir
    return sorted(deployment_dir.glob(f"*{FilenameConvention.RAW_COMPRESSED_EXT}"))


def is_processed(filename: FilenameConvention, paths: ProjectPaths) -> bool:
    return (
        any((paths.out_dir / "L2").glob(filename.l2_filereg))
        or any((paths.out_dir / "Reports").glob(filename.l1bqc_fail_report_filereg))
        or any((paths.out_dir / "Reports").glob(filename.l2_fail_report_filereg))
        or any(paths.sub_dir.rglob(filename.l2_filereg))
        or any(paths.sub_dir.rglob(filename.l1bqc_fail_report_filereg))
        or any(paths.sub_dir.rglob(filename.l2_fail_report_filereg))
    )


def get_anc(filename: FilenameConvention, paths: ProjectPaths) -> Path | None:
    if not paths.anc_dir.is_dir():
        return None
    files = sorted(item for item in paths.anc_dir.iterdir() if item.is_file() and item.name.endswith(".sb"))
    if not files:
        return None
    elif len(files) == 1:
        return files[0]
    # Assume daily files
    daily_files = sorted(paths.anc_dir.glob(f"*_Ancillary_{filename.date}.sb"))
    if not daily_files:
        logger.info(f"No ancillary file found for deployment {filename.deployment_dir_name} on {filename.date}.")
        return None
    if len(daily_files) > 1:
        logger.warning(f"Multiple ancillary files found for deployment {filename.deployment_dir_name} on {filename.date}.")
    return daily_files[0]


def uncompress_raw_file(filename: FilenameConvention, paths: ProjectPaths) -> Path | None:
    uncompressed_path = paths.local_wk_dir / "L0" / filename.raw_uncompressed_filename
    uncompressed_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=uncompressed_path.parent,
            prefix=f".{uncompressed_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as output:
            temporary_path = Path(output.name)
            with lzma.open(filename.raw_path, "rb") as source:
                shutil.copyfileobj(source, output.file)
        if temporary_path is None:
            raise RuntimeError("Failed to create a temporary decompression file")
        temporary_path.replace(uncompressed_path)
        return uncompressed_path
    except (EOFError, lzma.LZMAError) as error:
        logger.critical(f"Error decompressing {filename.raw_filename}: {error}")
        logger.debug(str(traceback.format_exc()))
        return None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def copy_results_to_shared_storage(filename: FilenameConvention, paths: ProjectPaths) -> None:
    # Copy L2 hdf and report files to shared storage
    for rel_dir, filereg in (
        (Path("L2"), filename.l2_filereg),
        (Path("Reports"), filename.l2_report_filereg),
        (Path("Reports"), filename.l1bqc_fail_report_filereg),
        (Path("Reports"), filename.l2_fail_report_filereg)
    ):
        destination_dir = paths.out_dir / rel_dir
        destination_dir.mkdir(parents=True, exist_ok=True)
        for output_file in (paths.local_wk_dir / rel_dir).glob(filereg):
            shutil.copy2(str(output_file), str(destination_dir / output_file.name))
    # Copy L2 SeaBASS files (handles different filename)
    destination_dir = paths.out_dir / "L2" / "SeaBASS"
    destination_dir.mkdir(parents=True, exist_ok=True)
    seabass_file = find_seabass_files(paths.local_wk_dir / "L2" / "SeaBASS", filename.raw_filename,
                                      time_window=timedelta(hours=2), expect_one_match=True)
    if seabass_file:
        shutil.copy2(str(seabass_file), str(destination_dir / seabass_file.name))


def process_raw_file(raw_file: Path, paths: ProjectPaths, local_cfg_file: Path | None = None) -> str:
    logger.debug(f"Processing raw file: {raw_file.name}")
    filename = FilenameConvention(raw_file)
    cfg_file = local_cfg_file if local_cfg_file is not None else paths.cfg_file
    if not cfg_file.exists():
        return "Failed to get configuration file"
    paths.local_wk_dir.mkdir(parents=True, exist_ok=True)
    uncompressed_file = uncompress_raw_file(filename, paths)
    if uncompressed_file is None:
        logger.warning(f"Failed to uncompress file {filename.raw_filename}.")
        return "Failed to uncompress raw file"
    ancillary_file = get_anc(filename, paths)
    if ancillary_file is None:
        logger.warning(f"No ancillary file found for {filename.raw_filename}.")
        return "No ancillary file found"
    # Get root logger and suppress its output to avoid cluttering the output with HyperCP logs
    try:
        os.environ['HYPERINSPACE_CMD'] = 'TRUE'
        hypercp_dir = Path(__file__).absolute().parents[2].joinpath("hypercp")  # Node specific
        os.chdir(hypercp_dir)  # Need to switch to root as path in Config files are relative
        root_logger = logging.getLogger()
        previous_level = root_logger.level
        verbose = root_logger.level <= logging.DEBUG
        try:
            if not verbose:
                root_logger.setLevel(logging.CRITICAL)  # Suppress HyperCP logging to avoid cluttering the output
            with open(os.devnull, 'w') as null_stream:
                stdout_context = nullcontext() if verbose else redirect_stdout(null_stream)
                stderr_context = nullcontext() if verbose else redirect_stderr(null_stream)
                with stdout_context, stderr_context:
                    # Hide all output as already recorded in the reports generated by HyperCP
                    from Main import Command
                    Command(str(cfg_file), "RAW", [str(uncompressed_file)], str(paths.local_wk_dir),
                            "L1A", str(ancillary_file), processMultiLevel=True)
        finally:
            root_logger.setLevel(previous_level)
    except Exception as error:
        logger.critical(f"Error processing {filename.raw_filename}: {error}")
        logger.debug(str(traceback.format_exc()))
        return f"Failed to process file: {error}"
    copy_results_to_shared_storage(filename, paths)
    return "Success"


def clean_up_shared_output(paths: ProjectPaths) -> None:
    if paths.local_wk_dir.exists():
        shutil.rmtree(paths.local_wk_dir)
        logger.info(f"Cleaned up node local working directory: {paths.local_wk_dir}")
