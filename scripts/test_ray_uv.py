"""
Test Ray + uv environment propagation across two cluster nodes.

Run from an Ubuntu cluster node inside the hypercp-deployment project.

Requirements:
    - Existing Ray cluster running
    - uv environment configured
    - Linux wheels accessible through /mnt/shared/wheels
"""

import argparse
import os
import platform
import sys
from pathlib import Path

import ray
from ray.util.scheduling_strategies import NodeAffinitySchedulingStrategy


@ray.remote(num_cpus=0.1)
def probe():
    import importlib.metadata
    import j6s
    import ocdb
    import hypercp_deployment
    from hypercp_deployment.resources import LOOKUP_TABLES

    return {
        "hostname": platform.node(),
        "python": sys.executable,
        "python_version": platform.python_version(),
        "j6s": importlib.metadata.version("j6s"),
        "ocdb": importlib.metadata.version("ocdb"),
        "j6s_location": getattr(j6s, "__file__", None),
        "ocdb_location": getattr(ocdb, "__file__", None),
        "hypercp_deployment_location": getattr(hypercp_deployment, "__file__", None),
        "lookup_tables": tuple(resource.filename for resource in LOOKUP_TABLES),
        "working_dir": str(Path.cwd()),
        "hypercp_source_available": Path("hypercp/Main.py").is_file(),
        "project_source_available": Path("src/hypercp_deployment/processing.py").is_file(),
        "pyproject_available": Path("pyproject.toml").is_file(),
        "lockfile_available": Path("uv.lock").is_file(),
        "tests_excluded": not Path("tests").exists(),
        "wheel_tools_excluded": not Path("conda_to_wheel").exists(),
        "uv_active": bool(os.environ.get("VIRTUAL_ENV")),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--address", default="auto")
    args = parser.parse_args()

    ray.init(address=args.address)

    nodes = [
        n
        for n in ray.nodes()
        if n["Alive"]
        and n.get("Resources", {}).get("CPU", 0) >= 0.1
    ]

    if len(nodes) < 2:
        raise RuntimeError(
            f"Need two active CPU nodes, found {len(nodes)}"
        )

    tasks = [
        probe.options(
            scheduling_strategy=NodeAffinitySchedulingStrategy(
                node_id=n["NodeID"],
                soft=False,
            )
        ).remote()
        for n in nodes[:2]
    ]

    results = ray.get(tasks)
    if len({result["hostname"] for result in results}) != len(results):
        raise RuntimeError("Ray probes did not execute on distinct hosts")

    for result in results:
        if not result["uv_active"]:
            raise RuntimeError(f"Ray worker did not activate a uv environment: {result}")
        for key in (
            "pyproject_available",
            "lockfile_available",
            "hypercp_source_available",
            "project_source_available",
            "tests_excluded",
            "wheel_tools_excluded",
        ):
            if not result[key]:
                raise RuntimeError(f"Ray working-directory check failed: {result}")
        print(result, flush=True)

    print("PASS: imports succeeded on two distinct nodes")


if __name__ == "__main__":
    main()