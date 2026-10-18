"""Ray orchestration for hypercp-deployment processing."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import logging
from pathlib import Path
from typing import Any, Iterable

import ray
from ray.util.scheduling_strategies import NodeAffinitySchedulingStrategy
try:
    from tqdm import tqdm
except ImportError:
    tqdm = None

from hypercp_deployment.config import ProjectPaths, load_paths
from hypercp_deployment.processing import (
    FilenameConvention,
    clean_up_shared_output,
    discover_raw_files,
    is_processed,
    process_raw_file,
)
from hypercp_deployment.resources import ensure_lookup_tables


logger = logging.getLogger(__name__)


# File processing has shared-storage side effects, so failed tasks are not replayed.
@ray.remote(max_retries=0)
def process_file(raw_file: str) -> str:
    paths = load_paths()
    ensure_lookup_tables(paths)
    return process_raw_file(Path(raw_file), paths)


@ray.remote(max_retries=0, num_cpus=0)
def _initialize_worker_resources() -> tuple[str, ...]:
    return tuple(str(path) for path in ensure_lookup_tables(load_paths()).values())


def initialize_resources_on_available_nodes() -> None:
    nodes = [
        node
        for node in ray.nodes()
        if node.get("Alive") and node.get("NodeID")
    ]
    if not nodes:
        raise RuntimeError("No live Ray nodes are available to initialize resources")

    logger.info("Initializing lookup tables on %d live Ray nodes", len(nodes))
    initialization_tasks = [
        _initialize_worker_resources.options(
            scheduling_strategy=NodeAffinitySchedulingStrategy(
                node_id=node["NodeID"],
                soft=True,
            )
        ).remote()
        for node in nodes
    ]
    ray.get(initialization_tasks)


def _run_with_ray(
    function: Any,
    inputs: Iterable[Path],
    address: str | None,
    max_in_flight: int | None,
    **init_kwargs: Any,
) -> None:
    started_ray = not ray.is_initialized()
    if started_ray:
        logger.info("Connecting to Ray cluster at %s", address)
        ray.init(address=address, **init_kwargs)

    inputs = list(inputs)
    progress = (
        tqdm(total=len(inputs), desc="HCP", unit="runs", smoothing=0)
        if tqdm
        else None
    )
    pending = []
    try:
        if inputs:
            initialize_resources_on_available_nodes()
        for raw_file in inputs:
            pending.append(function.remote(str(raw_file)))
            if max_in_flight and len(pending) >= max_in_flight:
                done, pending = ray.wait(pending, num_returns=1)
                ray.get(done[0])
                if progress:
                    progress.update(1)

        while pending:
            done, pending = ray.wait(pending, num_returns=1)
            ray.get(done[0])
            if progress:
                progress.update(1)
    finally:
        if progress:
            progress.close()
        if started_ray:
            ray.shutdown()


def process_deployment(
    deployment_id: int,
    force: bool = False,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    ray_address: str | None = None,
    ray_max_in_flight: int | None = 10,
    ray_init_kwargs: dict[str, Any] | None = None,
    paths: ProjectPaths | None = None,
) -> None:
    paths = paths or load_paths()
    if start_date is not None and start_date.tzinfo is None:
        start_date = start_date.replace(tzinfo=timezone.utc)
    if end_date is not None and end_date.tzinfo is None:
        end_date = end_date.replace(tzinfo=timezone.utc)
    if force:
        logger.info("Force processing deployment %d", deployment_id)
        clean_up_shared_output(deployment_id, paths)

    raw_files = discover_raw_files(deployment_id, paths)
    if not force:
        raw_files = [
            raw_file
            for raw_file in raw_files
            if not is_processed(FilenameConvention(raw_file), paths)
        ]
    if start_date is not None:
        raw_files = [
            raw_file
            for raw_file in raw_files
            if FilenameConvention(raw_file).datetime >= start_date
        ]
    if end_date is not None:
        raw_files = [
            raw_file
            for raw_file in raw_files
            if FilenameConvention(raw_file).datetime <= end_date
        ]

    _run_with_ray(
        process_file,
        raw_files,
        ray_address,
        ray_max_in_flight,
        **(ray_init_kwargs or {}),
    )


def process_multiple_deployments(
    deployment_list: list[int],
    force: bool = False,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    ray_address: str | None = None,
    ray_max_in_flight: int | None = 10,
    ray_init_kwargs: dict[str, Any] | None = None,
    paths: ProjectPaths | None = None,
) -> None:
    for deployment_id in deployment_list:
        process_deployment(
            deployment_id,
            force=force,
            start_date=start_date,
            end_date=end_date,
            ray_address=ray_address,
            ray_max_in_flight=ray_max_in_flight,
            ray_init_kwargs=ray_init_kwargs,
            paths=paths,
        )


def _parse_utc_date(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Distributed processing of HyperCP using Ray."
    )
    parser.add_argument(
        "deployments", type=int, nargs="+", help="Deployment IDs to process."
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Reprocess deployments after removing their shared outputs.",
    )
    parser.add_argument(
        "--start-date",
        type=_parse_utc_date,
        help="Start date filter (YYYY-MM-DD, UTC).",
    )
    parser.add_argument(
        "--end-date",
        type=_parse_utc_date,
        help="End date filter (YYYY-MM-DD, UTC).",
    )
    parser.add_argument(
        "--ray-address",
        default=None,
        help="Ray cluster address (default: connect to a local Ray instance).",
    )
    parser.add_argument(
        "--ray-max-in-flight",
        type=int,
        default=100,
        help="Maximum submitted tasks kept in flight (default: 100).",
    )
    args = parser.parse_args(argv)
    process_multiple_deployments(
        args.deployments,
        force=args.force,
        start_date=args.start_date,
        end_date=args.end_date,
        ray_address=args.ray_address,
        ray_max_in_flight=args.ray_max_in_flight,
    )
    return 0
