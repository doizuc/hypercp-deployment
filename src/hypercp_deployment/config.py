"""Paths used by the HyperCP deployment driver and Ray workers."""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


@dataclass(frozen=True)
class ProjectPaths:
    project_source_dir: Path
    hypercp_source_dir: Path
    shared_root: Path
    configuration_dir: Path
    characterization_dir: Path
    raw_data_dir: Path
    ancillary_data_dir: Path
    output_data_dir: Path
    submitted_data_dir: Path
    shared_wheels_dir: Path
    shared_lookup_table_dir: Path
    node_local_root: Path
    node_local_work_dir: Path
    node_local_lookup_cache_dir: Path


def _absolute_path(value: str | Path, relative_to: Path | None = None) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute() and relative_to is not None:
        path = relative_to / path
    return path.resolve()


def load_paths(
    environ: Mapping[str, str] | None = None,
    project_source_dir: Path | None = None,
) -> ProjectPaths:
    env = os.environ if environ is None else environ
    if project_source_dir is None:
        configured_project = env.get("HYPERCP_PROJECT_DIR")
        if configured_project:
            project_root = _absolute_path(configured_project)
        else:
            project_root = Path(__file__).resolve().parents[2]
            if not (project_root / "pyproject.toml").is_file():
                working_dir = Path.cwd().resolve()
                if (working_dir / "pyproject.toml").is_file():
                    project_root = working_dir
    else:
        project_root = _absolute_path(project_source_dir)

    hypercp_source = _absolute_path(
        env.get("HYPERCP_SOURCE_DIR", project_root / "hypercp"),
        relative_to=project_root,
    )
    configured_shared_root = env.get("PATH_TO_SHARED")
    if configured_shared_root:
        shared_root = _absolute_path(configured_shared_root, relative_to=project_root)
    elif Path("/mnt/shared").is_dir():
        shared_root = Path("/mnt/shared")
    else:
        shared_root = project_root / "shared_data"

    local_root = _absolute_path(
        env.get(
            "PATH_TO_LOCAL",
            Path(tempfile.gettempdir()) / "hypercp-deployment",
        ),
        relative_to=project_root,
    )
    cache_home = _absolute_path(
        env.get("XDG_CACHE_HOME", Path.home() / ".cache"),
        relative_to=project_root,
    )

    def configured_path(name: str, default: Path) -> Path:
        return _absolute_path(env.get(name, default), relative_to=project_root)

    return ProjectPaths(
        project_source_dir=project_root,
        hypercp_source_dir=hypercp_source,
        shared_root=shared_root,
        configuration_dir=configured_path(
            "PATH_TO_CFG", shared_root / "configurations"
        ),
        characterization_dir=configured_path(
            "PATH_TO_CAL", shared_root / "characterizations"
        ),
        raw_data_dir=configured_path("PATH_TO_RAW", shared_root / "raw"),
        ancillary_data_dir=configured_path(
            "PATH_TO_ANC", shared_root / "ancillaries"
        ),
        output_data_dir=configured_path(
            "PATH_TO_OUT", shared_root / "hypercp_out"
        ),
        submitted_data_dir=configured_path(
            "PATH_TO_SUB", shared_root / "submitted"
        ),
        shared_wheels_dir=configured_path(
            "PATH_TO_WHEELS", shared_root / "wheels"
        ),
        shared_lookup_table_dir=configured_path(
            "PATH_TO_LOOKUP_TABLES", shared_root / "lookup_tables"
        ),
        node_local_root=local_root,
        node_local_work_dir=configured_path("PATH_TO_WK", local_root / "wk"),
        node_local_lookup_cache_dir=configured_path(
            "PATH_TO_LUT_CACHE",
            cache_home / "hypercp-deployment" / "lookup_tables",
        ),
    )
