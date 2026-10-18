# hypercp-deployment

Production wrapper for NASA's HyperCP processor. Python dependencies are managed by uv; Ray supplies the existing cluster's automatic working-directory packaging and worker-side uv environments. Python 3.14 and uv are required.

## Initial setup

Clone the wrapper and initialize the pinned HyperCP submodule:

    git clone <hypercp-deployment-url>
    cd hypercp-deployment
    git submodule update --init --recursive

The submodule is pinned to a commit on upstream `dev`. Setup and processing do not update it. On Linux, make sure the Linux custom wheels exist in `/mnt/shared/wheels`, then resolve and install the project:

    uv lock
    uv sync --extra distributed --extra maintenance

This lock step needs the Linux wheel path to be mounted. The repository also contains macOS ARM64 wheels; on macOS, use the committed lock after it has been refreshed on Linux:

    uv sync --frozen --extra maintenance

The `ocdb` and `j6s` wheel sources are selected by uv platform markers, so Linux does not install the macOS wheel and macOS does not install the Linux wheel. Lock resolution is limited to the supported Linux x86-64 and macOS ARM64 targets; other platforms need their own wheel source and environment marker before they can be locked. Do not copy Linux wheels onto macOS or switch source paths by hand. The Python package uses the `src/` layout and is built with Hatchling.

Build custom wheels only when a package version or native payload needs changing. Inspect `/mnt/shared/wheels` before building:

    uv run --no-sync python scripts/build_linux_wheels.py

The Python builder stages outputs and refuses to replace existing wheel filenames. After reviewing or backing up a same-named artifact, explicitly allow replacement with:

    uv run --no-sync python scripts/build_linux_wheels.py --overwrite

The Linux `j6s` wheel is currently built with `--allow-unverified-binary`. It is not validated for native runtime compatibility until the Linux executable test below passes.

## Updating HyperCP

Explicitly update the submodule to the latest fetched `dev` commit:

    uv run --no-sync python scripts/update_hypercp.py

To pin the latest `master` commit instead:

    uv run --no-sync python scripts/update_hypercp.py --branch master

The updater fetches only the selected upstream branch, refuses to change a dirty or non-upstream checkout, and checks out the exact commit without staging or committing it. Review the update and its dependency file:

    git diff --submodule -- hypercp
    git -C hypercp diff <old-submodule-commit>..HEAD -- environment.yml

Use the previous submodule SHA shown by `git diff --submodule` in place of `<old-submodule-commit>`.

After validating the update, stage the new pin in the wrapper repository with `git add hypercp` and commit it when appropriate. Normal setup and processing never update the submodule.

Review whether upstream changed its Python dependencies:

    uv run --no-sync --extra maintenance python scripts/update_dependencies.py

If the proposed dependency diff is expected, apply it and review the wrapper diff:

    uv run --no-sync --extra maintenance python scripts/update_dependencies.py --apply
    git diff -- pyproject.toml

The updater edits only the marked HyperCP dependency block. Project-specific dependencies, including `ray[default]==2.59.0`, wheel pins and uv sources, remain outside that block. `ocdb-client` and `j6s` are converted to custom wheels separately; a change to either package requires reviewing/rebuilding the appropriate wheels and updating the pinned versions and platform-specific source paths. Do not rebuild wheels for an upstream source-only change.

When the reviewed dependency metadata or wrapper packaging configuration changes, regenerate the lock on Linux with `/mnt/shared/wheels` mounted, then synchronize and commit the matching `uv.lock`:

    uv lock
    uv sync --extra distributed --extra maintenance

On macOS, consume the committed lockfile without re-resolution:

    uv sync --frozen --extra maintenance

## Distributed processing

First check Ray's uv environment propagation, custom wheel imports and the files workers receive:

    uv run --extra distributed python scripts/test_ray_uv.py

Submit deployment IDs to the existing Ray cluster:

    uv run --extra distributed hypercp-deployment 7 8 --ray-address auto

If the project is not synchronized and its console command has not been installed, but Ray and the required dependencies are already present in the selected environment, call the package entry point directly:

    PYTHONPATH=src uv run --no-sync --extra distributed python -c 'from hypercp_deployment.distributed import main; raise SystemExit(main())' 7 8 --ray-address auto

`--no-sync` does not install dependencies; `PYTHONPATH=src` only makes the local package importable. Sync the project when possible to install the `hypercp-deployment` console command.

The command filters already-processed raw files. Optional date limits use UTC:

    uv run --extra distributed hypercp-deployment 7 --start-date 2026-01-01 --end-date 2026-01-31 --ray-address auto

`--force` removes the deployment's shared output directory before reprocessing; use it only when that deletion is intended. Ray schedules per-file work on available nodes and reuses its cached uv runtime environment. Project processing tasks are not automatically retried because they write and move shared outputs. Before processing, Ray attempts lookup-table initialization on every live node; each file task repeats the idempotent cache check in case a worker joined later.

Input datasets are read from `PATH_TO_RAW/<deployment>/`. Configurations come from `PATH_TO_CFG/<deployment>/`; ancillary inputs come from `PATH_TO_ANC/<deployment>/`. Results are moved to `PATH_TO_OUT/<deployment>/`. Node-local intermediate work is stored below `PATH_TO_WK` (default `/tmp/hypercp-deployment/wk`). HyperCP log files are written inside the worker's Ray working-directory package under `Logs/`; Ray worker stdout/stderr are in Ray's session logs. These worker-local logs are not a durable shared output location.

Configuration environment variables:

- `HYPERCP_PROJECT_DIR`: wrapper project source root; inferred from the installed source or current project if unset.
- `HYPERCP_SOURCE_DIR`: HyperCP source checkout; defaults to `<project>/hypercp`.
- `PATH_TO_SHARED`: shared NFS root; defaults to `/mnt/shared` when mounted, otherwise `<project>/shared_data`.
- `PATH_TO_CFG`, `PATH_TO_CAL`, `PATH_TO_RAW`, `PATH_TO_ANC`, `PATH_TO_OUT`, `PATH_TO_SUB`: deployment configurations, characterizations, raw inputs, ancillary inputs, outputs, and submitted SeaBASS files. Each defaults to its corresponding directory below `PATH_TO_SHARED`.
- `PATH_TO_LOCAL`: node-local work root; defaults to `/tmp/hypercp-deployment`.
- `PATH_TO_WK`: node-local processing work directory; defaults to `$PATH_TO_LOCAL/wk`.
- `PATH_TO_WHEELS`: shared wheel directory; defaults to `$PATH_TO_SHARED/wheels`.
- `PATH_TO_LOOKUP_TABLES`: optional shared lookup-table seed directory; defaults to `$PATH_TO_SHARED/lookup_tables`.
- `PATH_TO_LUT_CACHE`: persistent node-local lookup cache; defaults to `${XDG_CACHE_HOME:-~/.cache}/hypercp-deployment/lookup_tables`.

Relative overrides are resolved against the project root. `XDG_CACHE_HOME` controls the default cache root when `PATH_TO_LUT_CACHE` is unset.

## Lookup-table cache

HyperCP requires `Zhang_rho_db_expanded.mat`, `Z17_LUT_40.nc`, and `Z17_LUT_30.nc`. On a cache miss, workers download these resources from the NASA OceanColor URLs used by upstream HyperCP and validate the upstream MD5 checksums. The Zhang database is approximately 2.8 GB; each LUT is approximately 200 MB.

The cache persists under `PATH_TO_LUT_CACHE` on each worker. A file lock prevents concurrent duplicate downloads. Data is streamed to a temporary file, checksum-verified, and atomically published; the cache manifest tracks the resource version/checksum. A verified copy in `PATH_TO_LOOKUP_TABLES` or `hypercp/Data` seeds the node cache without a network download. Ray excludes only the three large data files from the working-directory archive; HyperCP source remains packaged. To update a resource version, review the upstream checksum and update its entry in `src/hypercp_deployment/resources.py`; a version mismatch will trigger validation and refresh.

## Tests

Run all fast unit tests. This bypasses uv synchronization, which is useful on macOS before the universal lockfile has been refreshed on Linux:

    PYTHONPATH=src uv run --no-sync python -m unittest discover -s tests -v

The suite checks dependency extraction, configuration paths, processing behavior, lookup-cache reuse/concurrency/interrupted downloads, Ray package exclusions, and node scheduling. It does not download the large lookup tables or require the live cluster.

Run HyperCP's upstream sample-data test separately after synchronizing the environment and ensuring required lookup tables are available. Upstream may download missing tables, including the approximately 2.8 GB database:

    PYTHONPATH="$PWD/hypercp" uv run --no-sync python hypercp/Tests/test_sample_data.py

Run the native j6s executable test on the Linux x86-64 cluster after installing the Linux wheel:

    PYTHONPATH=src uv run --no-sync python -m unittest discover -s tests -p 'test_j6s_native.py' -v

This checks ELF format, executable permission, `ldd` shared-library resolution, and an actual 6S model invocation. It is skipped on unsupported platforms; a skip on macOS does not validate the Linux executable.

Run the Ray + uv integration test on a driver connected to the cluster:

    uv run --extra distributed python scripts/test_ray_uv.py

It requires at least two live Ray nodes. It verifies worker uv activation, imports, included project files, excluded development files, and execution on two distinct hosts. It does not replace the Linux native j6s test.

## Troubleshooting

- **Missing custom wheel:** check the platform-specific path in `pyproject.toml`, confirm the file exists on that platform, and regenerate `uv.lock` on Linux with `/mnt/shared/wheels` mounted.
- **Incompatible wheel platform:** install only the wheel matching the current OS and architecture. uv source markers select Linux x86-64 or macOS ARM64; other platforms need a separately built wheel and source marker.
- **Missing native libraries or j6s failure:** run the native test above on Linux. If `ldd` reports `not found`, the wheel is not runtime-compatible; do not treat a successful Python import as native validation. The experimental `--allow-unverified-binary` build option suppresses build-time linkage checks only.
- **Ray uv runtime-environment failure:** confirm the `distributed` extra is installed, `pyproject.toml` and `uv.lock` are present in the Ray working directory, the Linux wheel files are readable on workers, and the lock is current. Do not install project environments manually on Ray nodes.
- **No available Ray workers:** check that Ray reports live nodes with CPU resources, then rerun the two-node integration probe. Lookup initialization uses soft node affinity, while actual file work can run on any eligible node.
- **Lookup-table download or checksum failure:** verify worker network access to the configured NASA OceanColor URL and available cache disk space. A failed or invalid temporary download is not used; rerun after restoring access. For offline setup, place checksum-verified tables in `PATH_TO_LOOKUP_TABLES`.
