import os
from dataclasses import dataclass, field
import logging
from pathlib import Path
from typing import Mapping, Iterable


logger = logging.getLogger(__name__)

driver_src_root = Path(__file__).absolute().parents[2]

@dataclass(frozen=True)
class ProjectPaths:
    # Shared paths (e.g., on NFS) that are accessible to all nodes in the cluster
    cfg_file: Path  # HyperCP Configuration file (.cfg)
    fid_rad_db_files: Iterable[Path]  # HyperCP Characterization directory (RADCAL, ANGULAR, POLAR, STRAY, and THERMAL; LINEAR is optional)
    cal_files: Iterable[Path]  # HyperCP Calibration directory (SAM_*.ini, Back_SAM_*.dat, Cal_SAM_*.dat)
    anc_dir: Path  # Path to ancillary data directory (e.g., wind, aot...)
    raw_dir: Path  # Path to raw data directory (e.g., .zip, .gz, .tar.gz)
    out_dir: Path  # Path to HyperCP output data directory (e.g., L1B, L2, SeaBASS)
    sub_dir: Path  # Path to submitted data directory (e.g., L1B, L2, SeaBASS)
    lut_dir: Path  # Path to shared source code directory (e.g., LUTs)
    # Local paths (e.g., on node-local storage) that are accessible only to the node
    local_wk_dir: Path  # Path to node-local working directory (e.g., HyperCP output)
    local_lut_dir: Path # Path to node-local LUT directory (e.g., HyperCP LUTs)



@dataclass(frozen=True)
class HypercpSourcePaths:
    """
    Paths to the HyperCP source code and its associated data directories.
    Initialize in ray.remote (to ensure it's the source code on the specific node)
    """
    src_dir: Path = field(default_factory=lambda: Path(__file__).parent.parent.parent / 'hypercp')

    @property
    def data_dir(self) -> Path:
        return self.src_dir / 'Data'

    @property
    def fid_rad_db_dir(self) -> Path:
        return self.data_dir / 'FidRadDB'

    @property
    def cfg_dir(self) -> Path:
        return self.src_dir / 'Config'


def _absolute_path(value: str | Path, relative_to: Path | None = None) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute() and relative_to is not None:
        path = relative_to / path
    return path.absolute()


def load_paths(environment: Mapping[str, str] | None = None) -> ProjectPaths:
    env = os.environ if environment is None else environment

    deployment_name = env.get("HYPERCP_DEPLOYMENT_NAME", None)

    configured_shared_root = env.get("PATH_TO_SHARED")
    if configured_shared_root:
        shared_root = _absolute_path(configured_shared_root)
    elif Path(f"/mnt/shared/datasets/{deployment_name}").is_dir():
        shared_root = Path(f"/mnt/shared/datasets/{deployment_name}")
    else:
        logger.warning(f"PATH_TO_SHARED not set and /mnt/shared/datasets/{deployment_name} does not exist. "
                       f"Using default {driver_src_root}/shared_data path.")
        shared_root = driver_src_root / "shared_data"

    return ProjectPaths(
        cfg_file=_absolute_path(env.get("HYPERCP_CFG_FILE", shared_root / "configurations" / "default.cfg")),
        fid_rad_db_files=_absolute_path(env.get("HYPERCP_FID_RAD_DB_FILES", shared_root / "characterizations")).iterdir(),
        cal_files=_absolute_path(env.get("HYPERCP_CAL_FILES", shared_root / "calibrations")).iterdir(),
        anc_dir=_absolute_path(env.get("HYPERCP_ANC_DIR", shared_root / "ancillaries")),
        raw_dir=_absolute_path(env.get("HYPERCP_RAW_DIR", shared_root / "raw")),
        out_dir=_absolute_path(env.get("HYPERCP_OUT_DIR", shared_root / "hypercp.out")),
        sub_dir=_absolute_path(env.get("HYPERCP_SUB_DIR", shared_root / "submitted")),
        lut_dir=_absolute_path(env.get("HYPERCP_LUT_DIR", shared_root / "hypercp.luts" )),
        local_wk_dir=_absolute_path(env.get("HYPERCP_LOCAL_WK_DIR", _absolute_path("~") / "hypercp.wk")),
        local_lut_dir=_absolute_path(env.get("HYPERCP_LOCAL_WK_DIR", _absolute_path("~") / "hypercp.lut")),
    )

