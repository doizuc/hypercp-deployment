import argparse
from collections import Counter
from datetime import datetime, timezone
import logging
from pathlib import Path
from typing import Any
from platform import node

import ray
from ray.util.scheduling_strategies import NodeAffinitySchedulingStrategy
try:
    from tqdm import tqdm
except ImportError:
    tqdm = None

from hypercp_deployment.config import ProjectPaths, HypercpSourcePaths, load_paths
from hypercp_deployment.processing import (
    FilenameConvention,
    clean_up_shared_output,
    discover_raw_files,
    is_processed,
    process_raw_file,
)
from hypercp_deployment.resources import ensure_luts, ensure_config, ensure_fid_rad_db


logger = logging.getLogger(__name__)


@ray.remote(max_retries=0, num_cpus=0)
def _initialize_worker_resources(paths: ProjectPaths, force: bool = False, driver_node_id: str = None) -> None:
    logger.debug(f"{node()}[{ray.get_runtime_context().get_node_id()}]: Initializing resources on node")
    # Get path to HyperCP source code on node
    node_id = ray.get_runtime_context().get_node_id()
    hcp_src_paths = HypercpSourcePaths()
    # Create the Logs directory in the HyperCP source code directory on the node if it doesn't exist (to prevent race conditions when multiple workers try to create it simultaneously).
    (hcp_src_paths.src_dir / "Logs").mkdir(exist_ok=True)
    # Ensure that the HyperCP source code directory has the required LUTs, configuration files, and FidRadDB files.
    ensure_luts(paths, hcp_src_paths, same_node=node_id == driver_node_id)
    ensure_config(paths, hcp_src_paths)
    ensure_fid_rad_db(paths, hcp_src_paths)
    if force:
        clean_up_shared_output(paths)


def initialize_resources_on_available_nodes(paths: ProjectPaths, force: bool = False) -> None:
    nodes = [node for node in ray.nodes() if node.get("Alive") and node.get("NodeID")]
    if not nodes:
        raise RuntimeError("No live Ray nodes are available to initialize resources.")
    logger.info(f"Initializing resources on {len(nodes)} live Ray nodes.")
    driver_node_id = ray.get_runtime_context().get_node_id()
    tasks = [
        _initialize_worker_resources.options(
            scheduling_strategy=NodeAffinitySchedulingStrategy(node_id=node["NodeID"], soft=False)
        ).remote(paths, force, driver_node_id)
        for node in nodes
    ]
    ray.get(tasks)
    logger.info("Resource initialization completed on all live Ray nodes.")


@ray.remote(max_retries=0)
def _process_raw_file(raw_file: Path, paths: ProjectPaths) -> str:
    # If node joins through the processing should ensure resources are available (however, it slows the process)
    # _initialize_worker_resources.remote(paths, False)
    # Adjust path to config file to point to the node-local HyperCP source code directory
    hcp_src_paths = HypercpSourcePaths()
    cfg_file = hcp_src_paths.cfg_dir / paths.cfg_file.name
    return process_raw_file(raw_file, paths, cfg_file)


def process_deployment(paths: ProjectPaths, force: bool = False,
                       start_date: datetime | None = None, end_date: datetime | None = None,
                       ray_address: str | None = None, max_in_flight: int | None = None,
                       ray_init_kwargs: dict[str, Any] | None = None,
                       enable_progress_bar: bool = False) -> None:
    if start_date is not None and start_date.tzinfo is None:
        start_date = start_date.replace(tzinfo=timezone.utc)
    if end_date is not None and end_date.tzinfo is None:
        end_date = end_date.replace(tzinfo=timezone.utc)

    # Get raw files to process
    raw_files = discover_raw_files(paths)
    if start_date is not None:
        raw_files = [raw_file for raw_file in raw_files if FilenameConvention(raw_file).datetime >= start_date]
    if end_date is not None:
        raw_files = [raw_file for raw_file in raw_files if FilenameConvention(raw_file).datetime <= end_date]
    counts_skipped = len(raw_files)
    raw_files = [raw_file for raw_file in raw_files if not is_processed(FilenameConvention(raw_file), paths)]
    counts_skipped -= len(raw_files)
    logger.info(f"Discovered {len(raw_files)} raw files to process (skipped {counts_skipped} already processed files).")

    # Initialize Ray if not already initialized
    started_ray = not ray.is_initialized()
    if started_ray:
        logger.info("Connecting to Ray cluster at %s", ray_address)
        ray.init(address=ray_address, **ray_init_kwargs or {})

    # Distribute processing of raw files across Ray cluster
    progress, pending, counts = None, [], Counter()

    def record_result(result: str) -> None:
        counts[result] += 1
        if progress:
            progress.update(1)

    try:
        if raw_files:
            initialize_resources_on_available_nodes(paths, force)
        if tqdm and enable_progress_bar:
            progress = tqdm(total=len(raw_files), desc="HCP", unit="runs", smoothing=0)
        for raw_file in raw_files:
            pending.append(_process_raw_file.remote(raw_file, paths))
            if max_in_flight and len(pending) >= max_in_flight:
                done, pending = ray.wait(pending, num_returns=1)
                record_result(ray.get(done[0]))
        while pending:
            done, pending = ray.wait(pending, num_returns=1)
            record_result(ray.get(done[0]))
    finally:
        if progress:
            progress.close()
        if started_ray:
            ray.shutdown()

    counts_success = counts["Success"] if "Success" in counts else 0
    counts_failed = sum(count for mode, count in counts.items() if mode != "Success")
    logger.info(f"Raw file processing completed: {counts_success} success, {counts_failed} failed, {counts_skipped} skipped")
    if counts_failed:
        logger.info(f"\tFailure modes:\n" + "\n".join(f"\t\t{mode}: {count}" for mode, count in sorted(counts.items()) if mode != "Success"))


def _parse_utc_date(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Distributed processing of HyperCP using Ray."
    )
    parser.add_argument(
        "deployment", type=str, help="Deployment name to process."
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
        "--max-in-flight",
        type=int,
        default=100,
        help="Maximum submitted tasks kept in flight (default: 100).",
    )
    args = parser.parse_args(argv)
    process_deployment(
        load_paths(),
        force=args.force,
        start_date=args.start_date,
        end_date=args.end_date,
        ray_address=args.ray_address,
        max_in_flight=args.max_in_flight,
    )
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
