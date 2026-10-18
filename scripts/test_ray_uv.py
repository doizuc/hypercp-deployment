"""
Test Ray + uv environment propagation across two cluster nodes.

Run from an Ubuntu cluster node inside the hypercp-prod project.

Requirements:
    - Existing Ray cluster running
    - uv environment configured
    - Linux wheels accessible through /mnt/shared/wheels
"""

import argparse
import os
import platform
import sys

import ray
from ray.util.scheduling_strategies import NodeAffinitySchedulingStrategy


@ray.remote(num_cpus=0.1)
def probe():
    import importlib.metadata
    import j6s
    import ocdb

    return {
        "hostname": platform.node(),
        "python": sys.executable,
        "python_version": platform.python_version(),
        "j6s": importlib.metadata.version("j6s"),
        "ocdb": importlib.metadata.version("ocdb"),
        "j6s_location": getattr(j6s, "__file__", None),
        "ocdb_location": getattr(ocdb, "__file__", None),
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

    for result in ray.get(tasks):
        print(result, flush=True)

    print("PASS: imports succeeded on two distinct nodes")


if __name__ == "__main__":
    main()