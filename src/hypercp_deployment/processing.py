"""HyperCP input discovery, preparation, invocation, and output collection."""

from __future__ import annotations

from datetime import datetime, timezone
from importlib import import_module
import lzma
import logging
from pathlib import Path
import shutil
import sys
import tempfile
import traceback
from typing import Callable

from hypercp_deployment.config import ProjectPaths, load_paths

logger = logging.getLogger(__name__)


class FilenameConvention:
    RAW_COMPRESSED_EXT = ".mlb.xz"
    RAW_UNCOMPRESSED_EXT = ".mlb"

    def __init__(self, raw_filename: Path):
        self._raw_filename = Path(raw_filename)
        if not self._raw_filename.name.endswith(self.RAW_COMPRESSED_EXT):
            raise ValueError(
                f"Expected a {self.RAW_COMPRESSED_EXT} file: {self._raw_filename}"
            )

        base_name = self._raw_filename.name[: -len(self.RAW_COMPRESSED_EXT)]
        parts = base_name.split("_")
        if len(parts) < 3:
            raise ValueError(f"Unexpected raw filename: {self._raw_filename.name}")

        self._instrument, self._date, self._time = parts[:3]
        try:
            self._deployment_id = int(self._raw_filename.parent.name)
        except ValueError as error:
            raise ValueError(
                f"Raw file must be inside a numeric deployment directory: "
                f"{self._raw_filename.parent}"
            ) from error

    @property
    def deployment_id(self) -> int:
        return self._deployment_id

    @property
    def deployment_dirname(self) -> str:
        return f"{self._deployment_id:03d}"

    @property
    def date(self) -> str:
        return self._date

    @property
    def time(self) -> str:
        return self._time

    @property
    def datetime(self) -> datetime:
        return datetime.strptime(
            f"{self._date}_{self._time}", "%Y%m%d_%H%M%S"
        ).replace(tzinfo=timezone.utc)

    @property
    def raw_path(self) -> Path:
        return self._raw_filename

    @property
    def raw_filename(self) -> str:
        return self._raw_filename.name

    @property
    def raw_uncompressed_filename(self) -> str:
        return self._raw_filename.name[: -len(".xz")]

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


def discover_raw_files(
    deployment_id: int, paths: ProjectPaths | None = None
) -> list[Path]:
    paths = paths or load_paths()
    deployment_dir = paths.raw_data_dir / f"{deployment_id:03d}"
    return sorted(deployment_dir.glob(f"*{FilenameConvention.RAW_COMPRESSED_EXT}"))


def is_processed(
    filename: FilenameConvention, paths: ProjectPaths | None = None
) -> bool:
    paths = paths or load_paths()
    return (
        any(paths.submitted_data_dir.rglob(filename.l2_filereg))
        or any(paths.submitted_data_dir.rglob(filename.l1bqc_fail_report_filereg))
        or any(paths.submitted_data_dir.rglob(filename.l2_fail_report_filereg))
        or any(
            (paths.output_data_dir / filename.deployment_dirname / "L2").glob(
                filename.l2_filereg
            )
        )
        or any(
            (paths.output_data_dir / filename.deployment_dirname / "Reports").glob(
                filename.l1bqc_fail_report_filereg
            )
        )
        or any(
            (paths.output_data_dir / filename.deployment_dirname / "Reports").glob(
                filename.l2_fail_report_filereg
            )
        )
    )


def get_anc(
    filename: FilenameConvention, paths: ProjectPaths | None = None
) -> Path | None:
    paths = paths or load_paths()
    deployment_ancillary_dir = (
        paths.ancillary_data_dir / filename.deployment_dirname
    )
    if not deployment_ancillary_dir.is_dir():
        return None

    files = sorted(
        item
        for item in deployment_ancillary_dir.iterdir()
        if item.is_file() and item.name.endswith(".sb")
    )
    if len(files) <= 1:
        return files[0] if files else None

    daily_files = sorted(
        deployment_ancillary_dir.glob(f"*_Ancillary_{filename.date}.sb")
    )
    if not daily_files:
        logger.info(
            "No ancillary file found for deployment %d on %s",
            filename.deployment_id,
            filename.date,
        )
        return None
    if len(daily_files) > 1:
        logger.warning(
            "Multiple ancillary files found for deployment %d on %s",
            filename.deployment_id,
            filename.date,
        )
    return daily_files[0]


def get_cfg(
    deployment_dirname: str, paths: ProjectPaths | None = None
) -> Path | None:
    paths = paths or load_paths()
    config_dir = paths.configuration_dir / deployment_dirname
    files = sorted(config_dir.glob("*.cfg"))
    if not files:
        logger.critical("No configuration file found for deployment %s", deployment_dirname)
        return None
    if len(files) > 1:
        logger.warning(
            "Multiple configuration files found for deployment %s",
            deployment_dirname,
        )
    return files[0]


def uncompress_raw_file(
    filename: FilenameConvention, paths: ProjectPaths | None = None
) -> Path | None:
    paths = paths or load_paths()
    uncompressed_path = (
        paths.node_local_work_dir
        / filename.deployment_dirname
        / "L0"
        / filename.raw_uncompressed_filename
    )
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


def copy_results_to_shared_storage(
    filename: FilenameConvention, paths: ProjectPaths | None = None
) -> None:
    paths = paths or load_paths()
    local_deployment_dir = (
        paths.node_local_work_dir / filename.deployment_dirname
    )
    local_l2_seabass_dir = local_deployment_dir / "L2" / "SeaBASS"

    for output_file in local_l2_seabass_dir.glob(filename.l2_filereg):
        destination_dir = (
            paths.output_data_dir / filename.deployment_dirname / "L2"
        )
        destination_dir.mkdir(parents=True, exist_ok=True)
        shutil.move(str(output_file), str(destination_dir / output_file.name))

    for output_file in local_l2_seabass_dir.glob(filename.l2_sb_filereg):
        destination_dir = (
            paths.output_data_dir
            / filename.deployment_dirname
            / "L2"
            / "SeaBASS"
        )
        destination_dir.mkdir(parents=True, exist_ok=True)
        shutil.move(str(output_file), str(destination_dir / output_file.name))

    local_reports_dir = local_deployment_dir / "Reports"
    report_patterns = (
        filename.l1bqc_fail_report_filereg,
        filename.l2_fail_report_filereg,
    )
    reports = dict.fromkeys(
        report
        for pattern in report_patterns
        for report in local_reports_dir.glob(pattern)
    )
    for report in reports:
        destination_dir = (
            paths.output_data_dir / filename.deployment_dirname / "Reports"
        )
        destination_dir.mkdir(parents=True, exist_ok=True)
        shutil.move(str(report), str(destination_dir / report.name))


def _load_hypercp_command(paths: ProjectPaths) -> Callable:
    project_path = str(paths.project_source_dir)
    hypercp_path = str(paths.hypercp_source_dir)
    if project_path not in sys.path:
        sys.path.insert(0, project_path)
    if hypercp_path not in sys.path:
        sys.path.insert(0, hypercp_path)
    return import_module("hypercp.Main").Command


def process_raw_file(
    raw_file: Path, paths: ProjectPaths | None = None
) -> str:
    paths = paths or load_paths()
    raw_file = Path(raw_file).resolve()
    filename = FilenameConvention(raw_file)
    uncompressed_file = uncompress_raw_file(filename, paths)
    if uncompressed_file is None:
        return "Failed to uncompress raw file"

    config_file = get_cfg(filename.deployment_dirname, paths)
    if config_file is None:
        return "Failed to get configuration file"
    ancillary_file = get_anc(filename, paths)
    local_output_dir = (
        paths.node_local_work_dir / filename.deployment_dirname
    )
    local_output_dir.mkdir(parents=True, exist_ok=True)

    try:
        command = _load_hypercp_command(paths)
        command(
            config_file,
            "RAW",
            uncompressed_file,
            local_output_dir,
            "L2",
            ancillary_file,
            processMultiLevel=True,
        )
    except Exception as error:
        logger.critical("Error processing %s: %s", raw_file.name, error)
        logger.debug("%s", traceback.format_exc())
        return f"Failed to process file: {error}\n\n{traceback.format_exc()}"

    copy_results_to_shared_storage(filename, paths)
    return "Success"


def clean_up_shared_output(
    deployment_id: int, paths: ProjectPaths | None = None
) -> None:
    paths = paths or load_paths()
    deployment_dir = paths.output_data_dir / f"{deployment_id:03d}"
    if deployment_dir.exists():
        shutil.rmtree(deployment_dir)
        logger.info("Cleaned up shared output directory: %s", deployment_dir)
