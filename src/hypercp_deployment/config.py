import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Iterable


src_root = Path(__file__).absolute().parents[2]

if src_root.is_relative_to("/mnt/data"):
    src_root = Path("/mnt/shared") / src_root.relative_to("/mnt/data")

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
    # Local paths (e.g., on node-local storage) that are accessible only to the node
    local_wk_dir: Path  # Path to node-local working directory (e.g., HyperCP output)
    # Path to shared source code
    shared_src_data_dir: Path = Path('/mnt/shared/projects/hypercp-deployment/hypercp/Data')
    # Resources paths, within source code being executed (local or shared)
    src_data_dir: Path = field(default_factory=lambda: src_root / 'hypercp' / 'Data')
    src_fid_rad_db_dir: Path = field(default_factory=lambda: src_root / 'hypercp' / 'Data' / 'FidRadDB')  # / TriOS, / SeaBird, or /DALEC
    src_cfg_dir: Path = field(default_factory=lambda: src_root / 'hypercp' / 'Config')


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
        shared_root = src_root / "shared_data"

    configured_shared_src_root = env.get("PATH_TO_SHARED_SRC")
    if configured_shared_src_root:
        shared_src_root = _absolute_path(configured_shared_src_root)
    elif Path("/mnt/shared/projects/hypercp-deployment/").is_dir():
        shared_src_root = Path("/mnt/shared/projects/hypercp-deployment/")
    else:
        shared_src_root = src_root

    local_root = _absolute_path("~") / 'hypercp.data'

    return ProjectPaths(
        cfg_file=_absolute_path(env.get("HYPERCP_CFG_FILE", shared_root / "configurations" / "default.cfg")),
        fid_rad_db_files=_absolute_path(env.get("HYPERCP_FID_RAD_DB_FILES", shared_root / "characterizations")).iterdir(),
        cal_files=_absolute_path(env.get("HYPERCP_CAL_FILES", shared_root / "calibrations")).iterdir(),
        anc_dir=_absolute_path(env.get("HYPERCP_ANC_DIR", shared_root / "ancillaries")),
        raw_dir=_absolute_path(env.get("HYPERCP_RAW_DIR", shared_root / "raw")),
        out_dir=_absolute_path(env.get("HYPERCP_OUT_DIR", shared_root / "hypercp.out")),
        sub_dir=_absolute_path(env.get("HYPERCP_SUB_DIR", shared_root / "submitted")),
        local_wk_dir=_absolute_path(env.get("HYPERCP_LOCAL_WK_DIR", local_root / "wk")),
        shared_src_data_dir=_absolute_path(env.get("HYPERCP_SHARED_SRC_DATA_DIR", shared_src_root / "hypercp" / "Data")),
        src_data_dir=_absolute_path(env.get("HYPERCP_SRC_DATA_DIR", src_root / "hypercp" / "Data")),
        src_fid_rad_db_dir=_absolute_path(env.get("HYPERCP_SRC_FID_RAD_DB_DIR", src_root / "hypercp" / "Data" / "FidRadDB")),
        src_cfg_dir=_absolute_path(env.get("HYPERCP_SRC_CFG_DIR", src_root / "hypercp" / "Config")),
    )

