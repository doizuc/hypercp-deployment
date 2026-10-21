from pathlib import Path

from hypercp_deployment.config import ProjectPaths
from hypercp_deployment.distributed import process_deployment

# Deployment id
deployment_id = '002'
site = 'Socheongcho'

dataset_root = Path('/mnt/shared/datasets/vdiup.ess/')
local_root = Path("~").expanduser() / 'hypercp.data'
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
    anc_dir=dataset_root / 'anc' / site,
    raw_dir=dataset_root / 'raw' / deployment_id,
    out_dir=dataset_root / 'hcp.out' / deployment_id,
    sub_dir=dataset_root / 'submitted' / deployment_id,
    local_wk_dir=local_root / 'wk' / deployment_id,
    shared_src_data_dir=Path('/mnt/shared/projects/hypercp-deployment/hypercp/Data'),
)


if __name__ == "__main__":
    ray_address = 'auto'
    ray_init = {'runtime_env': {
        "env_vars": {
            "PYTHONPATH": "/mnt/shared/projects/hypercp-deployment/src:/mnt/shared/projects/hypercp-deployment",
        },
    }}
    process_deployment(paths, force=False, ray_address=ray_address, ray_init_kwargs=ray_init)
