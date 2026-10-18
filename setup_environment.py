import subprocess
import os
import argparse
import re
from pathlib import Path

from conda_to_wheel import build_j6s, convert, download_conda_package, host_subdir


# These packages are published only on the ``ocdb`` Conda channel.  Convert
# them to local wheels so uv can install them.
CONDA_WHEEL_PACKAGES = (
    ("ocdb-client", "ocdb"),
    ("j6s", "conda-forge"),
)
CONDA_WHEEL_PACKAGE_NAMES = frozenset(package for package, _ in CONDA_WHEEL_PACKAGES)
WHEEL_DIRECTORY = "wheels"


def wheel_distribution_name(wheel_path):
    """Return the normalized distribution name encoded in a wheel filename."""
    return wheel_path.name.split('-', 1)[0].replace('_', '-')


def parse_yaml_simple(file_path):
    """
    A very basic YAML parser to extract dependencies from environment.yml 
    without needing the PyYAML library.
    """
    dependencies = []
    pip_dependencies = []
    is_dependencies_section = False
    is_pip_section = False

    with open(file_path, 'r') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            
            if line.startswith('dependencies:'):
                is_dependencies_section = True
                continue
            
            if is_dependencies_section and line.startswith('- pip:'):
                is_pip_section = True
                continue
            
            if is_dependencies_section:
                if line.startswith('-'):
                    dep = line[1:].strip()
                    if is_pip_section:
                        pip_dependencies.append(dep)
                    else:
                        dependencies.append(dep)
                elif not line.startswith(' '):
                    is_dependencies_section = False
                    is_pip_section = False

    return dependencies + pip_dependencies

def get_repo_name(url):
    """Extracts the repository name from a GitHub URL."""
    name = url.rstrip('/').split('/')[-1]
    if name.endswith('.git'):
        name = name[:-4]
    return name

def sync_uv_environment():
    """Synchronize the project's uv environment with pyproject.toml."""
    print("Synchronizing the uv environment...")
    try:
        subprocess.run(["uv", "sync", "--extra", "distributed"], check=True)
    except FileNotFoundError:
        print("Error: uv is not installed or is not available on PATH.")
        return False
    except subprocess.CalledProcessError as e:
        print(f"Error synchronizing the uv environment: {e}")
        return False
    return True


def run_sample_data_test(repo_dir):
    """Run the sample-data test externally using the synchronized uv environment."""
    repo_path = Path(repo_dir).resolve()
    test_file = repo_path / "Tests" / "test_sample_data.py"
    if not test_file.is_file():
        print(f"Could not find sample-data test at: {test_file}")
        return False

    environment = os.environ.copy()
    existing_pythonpath = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(repo_path), existing_pythonpath) if part
    )

    print(f"\nRunning sample-data test: {test_file}")
    try:
        subprocess.run(
            ["uv", "run", "--no-sync", "python", str(test_file)],
            check=True,
            cwd=repo_path,
            env=environment,
        )
    except FileNotFoundError:
        print("Error: uv is not installed or is not available on PATH.")
        return False
    except subprocess.CalledProcessError as e:
        print(f"Sample-data test failed: {e}")
        return False
    return True


def main(repo_url, branch, force_pull=False, sync=False, test=False):
    repo_name = get_repo_name(repo_url)
    repo_dir = repo_name
    
    # 1. Pull the repo (shallow clone)
    if os.path.exists(repo_dir) and not force_pull:
        print(f"Repository already exists at {repo_dir}; skipping clone.")
    else:
        if os.path.exists(repo_dir):
            print(f"Removing existing repository at {repo_dir} before cloning...")
            import shutil
            shutil.rmtree(repo_dir)

        print(f"Cloning {repo_url} (branch: {branch})...")
        import shutil
        try:
            subprocess.run(["git", "clone", "--depth", "1", "--branch", branch, repo_url, repo_dir], check=True)
        except subprocess.CalledProcessError as e:
            print(f"Error cloning repository: {e}")
            print(f"\nTip: Verify if the branch '{branch}' exists. You can try: python setup_environment.py --branch main")
            return

    # 2. Locate environment.yml
    env_file = None
    for root, dirs, files in os.walk(repo_dir):
        if "environment.yml" in files:
            env_file = os.path.join(root, "environment.yml")
            break
            
    if not env_file:
        print("Could not find environment.yml in the cloned repository.")
        return

    print(f"Found environment file at: {env_file}")
    
    try:
        all_deps = parse_yaml_simple(env_file)
    except Exception as e:
        print(f"Error parsing environment.yml: {e}")
        return
    
    # Mapping for package renames
    renames = {
        'pyqt': 'pyqt5',
        'pytables': 'tables'
    }
    final_deps = []

    for dep in all_deps:
        match = re.match(r'^([a-zA-Z0-9\-_.]+)', dep)
        if match:
            package_name = match.group(1).lower()
            
            # Exclude Python
            if package_name == 'python':
                continue

            # These Conda-only packages are converted to wheels below.
            if package_name in CONDA_WHEEL_PACKAGE_NAMES:
                continue
                
            # Handle renames
            if package_name in renames:
                new_name = renames[package_name]
                # Replace only the package name part of the string
                dep = re.sub(r'^' + re.escape(match.group(1)), new_name, dep)
            
            # Clean up conda '=' to '>=' for uv/pip compatibility
            cleaned_dep = dep.replace('=', '>=') if '=' in dep else dep
            final_deps.append(cleaned_dep)
        else:
            final_deps.append(dep)

    wheel_sources = {}
    for package, channel in CONDA_WHEEL_PACKAGES:
        try:
            print(f"Downloading {package} from the {channel} Conda channel...")
            archive = download_conda_package(channel, package)
            try:
                if package == "j6s":
                    subdir = host_subdir()
                    if subdir is None:
                        raise RuntimeError("j6s is only supported on macOS, Linux, and 64-bit Windows")
                    sixs_archive = download_conda_package(channel, "sixs_json", subdir=subdir)
                    try:
                        # The upstream binary currently needs libgfortran.  This
                        # mirrors the installation check in test_packages.py:
                        # build a wheel without certifying a portable runtime.
                        wheel = build_j6s(archive, sixs_archive, subdir, Path(WHEEL_DIRECTORY), allow_unverified=True)
                    finally:
                        sixs_archive.unlink(missing_ok=True)
                else:
                    wheel = convert(archive, Path(WHEEL_DIRECTORY))
            finally:
                archive.unlink(missing_ok=True)
            distribution = wheel_distribution_name(wheel)
            final_deps.append(distribution)
            wheel_sources[distribution] = wheel
            print(f"Converted {package} to {wheel}")
        except Exception as e:
            print(f"Error preparing {package}: {e}")
            return

    # 3. Create pyproject.toml structure
    try:
        with open("pyproject.toml", "w") as f:
            f.write("[project]\n")
            f.write(f'name = "{repo_name}-prod"\n')
            f.write('version = "0.1.0"\n')
            f.write(f'description = "Converted from {repo_name} environment.yml"\n')
            f.write('requires-python = ">=3.14"\n')
            f.write('dependencies = [\n')
            for dep in final_deps:
                f.write(f'    "{dep}",\n')
            f.write(']\n\n')
            f.write('[project.optional-dependencies]\n')
            f.write('distributed = [\n')
            f.write('    "ray[default]>=2.53.0",\n')
            f.write(']\n\n')
            f.write("[tool.uv]\n")
            f.write('managed = true\n\n')
            if wheel_sources:
                f.write("[tool.uv.sources]\n")
                for distribution, wheel in wheel_sources.items():
                    f.write(f'{distribution} = {{ path = "{wheel.as_posix()}" }}\n')
    except Exception as e:
        print(f"Error writing pyproject.toml: {e}")
        return

    print(f"Successfully converted environment.yml to pyproject.toml for {repo_name}")
    if sync or test:
        if not sync and test:
            print("\nThe sample-data test requires a synchronized uv environment.")
        if not sync_uv_environment():
            return
    else:
        print("\nTo synchronize the uv environment, run:")
        print("    uv sync --extra distributed")

    if test:
        run_sample_data_test(repo_dir)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Clone a repo and convert environment.yml to pyproject.toml")
    parser.add_argument("--repo", type=str, default="https://github.com/nasa/hypercp",
                        help="The GitHub repository URL (default: nasa/hypercp)")
    parser.add_argument("--branch", type=str, default="dev",
                        help="The branch to pull (default: dev)")
    parser.add_argument("--force-pull", action="store_true",
                        help="Delete any existing local repository and clone it again")
    parser.add_argument("--uv-sync", action="store_true",
                        help="Synchronize the uv environment after writing pyproject.toml")
    parser.add_argument("--test", action="store_true",
                        help="Synchronize uv and run hypercp/Tests/test_sample_data.py externally")

    args = parser.parse_args()
    main(args.repo, args.branch, args.force_pull, args.uv_sync, args.test)
