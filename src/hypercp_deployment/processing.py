from datetime import datetime, timezone
import lzma
import logging
import os
from pathlib import Path
import shutil
import sys
import tempfile
import traceback

sys.path.insert(0, str(Path(__file__).absolute().parents[2] / "hypercp"))  # Required by HyperCP to find its modules.

from hypercp.Main import Command
from hypercp_deployment.config import ProjectPaths, load_paths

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

    @property
    def l2_sb_filereg(self) -> str:
        return f"*{self._date}_{self._time}_L2_*.sb"


def discover_raw_files(paths: ProjectPaths | None = None) -> list[Path]:
    paths = paths or load_paths()
    deployment_dir = paths.raw_dir
    return sorted(deployment_dir.glob(f"*{FilenameConvention.RAW_COMPRESSED_EXT}"))


def is_processed(filename: FilenameConvention, paths: ProjectPaths | None = None) -> bool:
    paths = paths or load_paths()
    return (
        any((paths.out_dir / "L2").glob(filename.l2_filereg))
        or any((paths.out_dir / "Reports").glob(filename.l1bqc_fail_report_filereg))
        or any((paths.out_dir / "Reports").glob(filename.l2_fail_report_filereg))
        or any(paths.sub_dir.rglob(filename.l2_filereg))
        or any(paths.sub_dir.rglob(filename.l1bqc_fail_report_filereg))
        or any(paths.sub_dir.rglob(filename.l2_fail_report_filereg))
    )


def get_anc(filename: FilenameConvention, paths: ProjectPaths | None = None) -> Path | None:
    paths = paths or load_paths()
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


def uncompress_raw_file(filename: FilenameConvention, paths: ProjectPaths | None = None) -> Path | None:
    paths = paths or load_paths()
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
        logger.critical("Error processing %s: %s", filename.raw_filename, error)
        return None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def copy_results_to_shared_storage(filename: FilenameConvention, paths: ProjectPaths | None = None) -> None:
    paths = paths or load_paths()
    for rel_dir, filereg in (
        (Path("L2"), filename.l2_filereg),
        (Path("L2") / "SeaBASS", filename.l2_sb_filereg),
        (Path("Reports"), filename.l2_report_filereg),
        (Path("Reports"), filename.l1bqc_fail_report_filereg),
        (Path("Reports"), filename.l2_fail_report_filereg)
    ):
        destination_dir = paths.out_dir / rel_dir
        destination_dir.mkdir(parents=True, exist_ok=True)
        for output_file in (paths.local_wk_dir / rel_dir).glob(filereg):
            shutil.move(str(output_file), str(destination_dir / output_file.name))


def process_raw_file(raw_file: Path, paths: ProjectPaths | None = None) -> str:
    paths = paths or load_paths()
    filename = FilenameConvention(raw_file)
    if not paths.cfg_file.exists():
        return "Failed to get configuration file"
    paths.local_wk_dir.mkdir(parents=True, exist_ok=True)
    uncompressed_file = uncompress_raw_file(filename, paths)
    if uncompressed_file is None:
        return "Failed to uncompress raw file"
    ancillary_file = get_anc(filename, paths)
    try:
        os.environ['HYPERINSPACE_CMD'] = 'TRUE'
        # os.chdir(paths.src_data_dir.parent)  # Need to switch to root as path in Config files are relative
        Command(str(paths.cfg_file), "RAW", str(uncompressed_file), str(paths.local_wk_dir),
                "L1A", ancillary_file, processMultiLevel=True)
    except Exception as error:
        logger.critical(f"Error processing {filename.raw_filename}:{error}")
        logger.debug(str(traceback.format_exc()))
        return f"Failed to process file: {error}\n\n{traceback.format_exc()}"
    copy_results_to_shared_storage(filename, paths)
    return "Success"


def clean_up_shared_output(paths: ProjectPaths | None = None) -> None:
    paths = paths or load_paths()
    if paths.local_wk_dir.exists():
        shutil.rmtree(paths.local_wk_dir)
        logger.info(f"Cleaned up node local working directory: {paths.local_wk_dir}")
