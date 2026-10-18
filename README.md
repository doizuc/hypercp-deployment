# HyperCP uv environment

This repository converts HyperCP's Conda environment into a uv-managed Python environment. It requires Python 3.14 or newer and uv.


## Create the virtual environment
From the repository root, create a virtual environment using Python 3.14 (or a newer compatible Python):

    uv venv --python 3.14

Activate the environment when you want to invoke `python` directly:

    source .venv/bin/activate

On Windows PowerShell, use:

    .venv\Scripts\Activate.ps1


## Build and sync the HyperCP environment
Run the setup script from this repository's root:

    python setup_environment.py --uv-sync

The script clones the default `dev` branch of [`nasa/hypercp`](https://github.com/nasa/hypercp) into `./hypercp`, reads its `environment.yml`, converts the required Conda-only packages into local wheels under `./wheels`, and writes this repository's `pyproject.toml`. The `--uv-sync` flag then runs `uv sync` to install the generated dependency set into `.venv`.

To target a different source repository or branch, supply `--repo` and `--branch`:

    python setup_environment.py --repo https://github.com/nasa/hypercp --branch dev --uv-sync

Subsequent runs keep the existing `./hypercp` clone. To replace it with a fresh shallow clone, add `--force-pull`. This deletes that clone before downloading it again.

If you changed `pyproject.toml` yourself, synchronize the environment with:

    uv sync


## Run the HyperCP test
Build, sync, and run HyperCP's sample-data test in one command:

    python setup_environment.py --uv-sync --test

The test executed is `hypercp/Tests/test_sample_data.py`. It runs through the synchronized environment with `uv run --no-sync`, so no additional dependency resolution occurs while testing.

To rerun the test after the environment is already synchronized:

    PYTHONPATH="$PWD/hypercp" uv run --no-sync python hypercp/Tests/test_sample_data.py
