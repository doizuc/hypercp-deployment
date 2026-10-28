from pathlib import Path

from hypercp_deployment.config import ProjectPaths, HypercpSourcePaths, driver_src_root
from hypercp_deployment.distributed import process_deployment

# Deployment id
deployment_id = '002'
site = 'Socheongcho'

dataset_root = Path('/mnt/shared/datasets/vdiup.ess/')
char_dir = dataset_root / 'cals' /'SAM8832'
paths = ProjectPaths(
    cfg_file=dataset_root / 'cfg' / f'VDIUP_ESS_{site}_D01.cfg',
    fid_rad_db_files=(
        char_dir / 'calibration' / '20241030T101808Z' / 'CP_SAM_8832_RADCAL_20241030101808.txt',
        char_dir / 'angular_response' / '20241108T092528Z' / 'CP_SAM_8832_ANGULAR_20241108092528.txt',
        char_dir / 'linearity' / '20241030T101808Z' / 'CP_SAM_8832_LIN_20241030101808.txt',
        char_dir / 'spectral_stray_light' / '20260623T080131Z' / 'CP_SAM_8832_STRAY_20260623080131.txt',
        char_dir / 'thermal_response' / '20260626T233801Z' / 'CP_SAM_8832_THERMAL_20260626233801.txt',
    ),
    cal_files=(
        char_dir / 'calibration' / '20241030T101808Z' / 'Back_SAM_8832.dat',
        char_dir / 'calibration' / '20241030T101808Z' / 'Cal_SAM_8832.dat',
        char_dir / 'calibration' / '20241030T101808Z' / 'SAM_8832.ini',
    ),
    anc_dir=dataset_root / 'anc' / (site + '.sb'),
    raw_dir=dataset_root / 'raw' / deployment_id,
    out_dir=dataset_root / 'hcp.out' / deployment_id,
    sub_dir=dataset_root / 'submitted' / deployment_id,
    lut_dir=Path('/mnt/shared/projects/hypercp-luts'),
    local_wk_dir=Path('~').expanduser() / 'hypercp.ray' / deployment_id,
    local_lut_dir=Path('~').expanduser() / 'hypercp.ray' / 'lut'
)


import platform
import ray
from ray.util.scheduling_strategies import NodeAffinitySchedulingStrategy

@ray.remote(num_cpus=0.1)
def probe():
    return {
        "hostname": platform.node(),
        "driver_src_root": str(driver_src_root),
        "paths": paths,
        "hcp_src_paths": str(HypercpSourcePaths()),
    }


def debug():
    ray_address = 'auto'
    ray.init(address=ray_address)

    nodes = [node for node in ray.nodes() if node.get("Alive") and node.get("NodeID")]
    tasks = [
        probe.options(
            scheduling_strategy=NodeAffinitySchedulingStrategy(node_id=node["NodeID"], soft=False)
        ).remote()
        for node in nodes
    ]
    results = ray.get(tasks)
    for result in results:
        if 'hostname' in result:
            print(f"Node {result['hostname']}")
        for key, value in result.items():
            if isinstance(value, (str, Path)):
                print(f"\t{key}: {value}")
            elif isinstance(value, ProjectPaths):
                print(f"\t{key}:")
                for k, v in value.__dict__.items():
                    print(f"\t\t{k}: {v}")

if __name__ == "__main__":
    import logging
    def setup_worker_logging():
        logging.basicConfig(level=logging.INFO)
        # logging.getLogger("hypercp_deployment").setLevel(logging.DEBUG)
    ray_init = dict(runtime_env={"worker_process_setup_hook": setup_worker_logging})
    # debug()
    # ray_address = 'auto'
    process_deployment(paths, force=False, ray_address='auto', ray_init_kwargs=ray_init)
