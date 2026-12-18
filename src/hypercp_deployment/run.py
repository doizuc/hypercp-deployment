"""
Run HyperCP on a distributed Ray cluster.
This script is intended to be run on a head node of a Ray cluster, and will submit tasks to the cluster for processing.
"""
import argparse
import logging
from pathlib import Path

from hypercp_deployment.config import load_run_paths
from hypercp_deployment.distributed import process_deployment


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cfg_toml_file", type=Path,
                        help="TOML configuration file with path to dataset, calibrations, configurations, "
                             "and other elements required by HyperCP.")
    parser.add_argument("--debug-driver", action="store_true",
                        help="Enable debug logging for the driver process.")
    parser.add_argument("--debug-workers", action="store_true",
                        help="Enable debug logging for the worker processes.")
    args = parser.parse_args()
    # Load Paths
    paths = load_run_paths(args.cfg_toml_file)
    # Setup Ray Workers' Logging Level
    def setup_worker_logging():
        logging.basicConfig(level=logging.DEBUG if args.debug_workers else logging.INFO)
    ray_init = dict(runtime_env={"worker_process_setup_hook": setup_worker_logging})
    # Setup Driver's Logging Level
    logging.basicConfig(level=logging.DEBUG if args.debug_driver else logging.INFO)
    # Display Paths
    logging.info(f"TOML file: {args.cfg_toml_file}")
    logging.debug(paths)
    # Start Processing
    process_deployment(paths, force=False, ray_address='auto', ray_init_kwargs=ray_init, enable_progress_bar=False)
