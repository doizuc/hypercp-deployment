#!/usr/bin/env python3
"""Review or apply Python dependencies declared by HyperCP's environment.yml."""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

BEGIN_MARKER = "# BEGIN HYPERCP DEPENDENCIES"
END_MARKER = "# END HYPERCP DEPENDENCIES"
CONDA_RENAMES = {"pyqt": "pyqt5", "pytables": "tables"}
CUSTOM_WHEEL_PACKAGES = {"ocdb-client", "j6s"}
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _normalize_conda_dependency(specification: str) -> str | None:
    value = specification.strip()
    if "::" in value:
        _, value = value.rsplit("::", 1)

    match = re.match(r"^([A-Za-z0-9_.-]+)(.*)$", value)
    if match is None:
        raise ValueError(f"Unsupported Conda dependency: {specification!r}")

    name = match.group(1).lower()
    remainder = match.group(2).strip()
    if name == "python":
        return None
    if name in CUSTOM_WHEEL_PACKAGES:
        if remainder:
            raise ValueError(
                f"{name} has an upstream version constraint; review its wheel separately: "
                f"{specification!r}"
            )
        return None
    name = CONDA_RENAMES.get(name, name)

    if not remainder:
        return name
    if remainder.startswith("=") and not remainder.startswith(("==", "===")):
        version = remainder[1:].split("=", 1)[0].strip()
        if not version:
            raise ValueError(f"Invalid Conda version constraint: {specification!r}")
        remainder = f"=={version}"
    elif not remainder.startswith(("==", "!=", ">=", "<=", ">", "<", "~=")):
        raise ValueError(f"Unsupported Conda version constraint: {specification!r}")
    elif "=" in remainder[2:]:
        raise ValueError(f"Unsupported Conda build constraint: {specification!r}")

    return f"{name}{remainder}"


def extract_dependencies(environment_file: Path) -> list[str]:
    """Extract supported Conda and pip requirements without changing project files."""
    try:
        import yaml
    except ImportError as error:
        raise RuntimeError(
            "PyYAML is required; run this tool with `uv run --extra maintenance`."
        ) from error

    try:
        environment = yaml.safe_load(environment_file.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise ValueError(f"Could not parse {environment_file}: {error}") from error

    if not isinstance(environment, dict) or not isinstance(environment.get("dependencies"), list):
        raise ValueError(f"{environment_file} must contain a dependencies list")

    requirements: list[str] = []
    for dependency in environment["dependencies"]:
        if isinstance(dependency, str):
            requirement = _normalize_conda_dependency(dependency)
            if requirement is not None:
                requirements.append(requirement)
            continue

        if not isinstance(dependency, dict) or set(dependency) != {"pip"}:
            raise ValueError(f"Unsupported environment dependency entry: {dependency!r}")
        pip_dependencies = dependency["pip"]
        if not isinstance(pip_dependencies, list) or not all(
            isinstance(item, str) for item in pip_dependencies
        ):
            raise ValueError("The environment.yml pip entry must be a list of strings")
        requirements.extend(item.strip() for item in pip_dependencies if item.strip())

    if len(requirements) != len(set(requirements)):
        raise ValueError("environment.yml contains duplicate Python dependency entries")
    return requirements


def read_managed_dependencies(text: str) -> list[str]:
    begin = text.count(BEGIN_MARKER)
    end = text.count(END_MARKER)
    if begin != 1 or end != 1:
        raise ValueError("pyproject.toml must contain exactly one dependency marker pair")

    marker_start = text.index(BEGIN_MARKER)
    marker_end = text.index(END_MARKER)
    if marker_end < marker_start:
        raise ValueError("Dependency markers are out of order")
    body_start = text.index("\n", marker_start) + 1
    body_end = marker_end

    body = text[body_start:body_end]
    try:
        parsed = tomllib.loads(f"dependencies = [\n{body}\n]")
    except tomllib.TOMLDecodeError as error:
        raise ValueError(f"Invalid managed dependency list: {error}") from error
    return parsed["dependencies"]


def apply_dependencies(pyproject_file: Path, requirements: list[str]) -> None:
    """Replace only the marked upstream dependency entries in pyproject.toml."""
    text = pyproject_file.read_text(encoding="utf-8")
    read_managed_dependencies(text)
    marker_start = text.index(BEGIN_MARKER)
    body_start = text.index("\n", marker_start) + 1
    body_end = text.index(END_MARKER, body_start)
    replacement = "".join(f"    {json.dumps(requirement)},\n" for requirement in requirements)
    updated = text[:body_start] + replacement + text[body_end:]
    tomllib.loads(updated)

    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=pyproject_file.parent,
            prefix=f".{pyproject_file.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            temporary_file.write(updated)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        if temporary_path is None:
            raise RuntimeError("Failed to create a temporary pyproject.toml")
        os.replace(temporary_path, pyproject_file)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _run_sync(project_root: Path) -> None:
    subprocess.run(
        ["uv", "sync", "--extra", "distributed"],
        cwd=project_root,
        check=True,
    )


def _run_sample_data_test(project_root: Path) -> None:
    hypercp_path = project_root / "hypercp"
    test_file = hypercp_path / "Tests" / "test_sample_data.py"
    if not test_file.is_file():
        raise FileNotFoundError(f"Could not find HyperCP sample-data test: {test_file}")

    environment = os.environ.copy()
    existing_pythonpath = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(hypercp_path), existing_pythonpath) if part
    )
    subprocess.run(
        ["uv", "run", "--no-sync", "python", str(test_file)],
        cwd=hypercp_path,
        env=environment,
        check=True,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="replace only the marked dependency entries in pyproject.toml",
    )
    parser.add_argument(
        "--sync",
        "--uv-sync",
        dest="sync",
        action="store_true",
        help="run uv sync --extra distributed after reviewing/applying dependencies",
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="sync the environment and run HyperCP's sample-data test",
    )
    args = parser.parse_args(argv)
    project_root = PROJECT_ROOT
    environment_file = project_root / "hypercp" / "environment.yml"
    pyproject_file = project_root / "pyproject.toml"

    try:
        requirements = extract_dependencies(environment_file)
        current = read_managed_dependencies(pyproject_file.read_text(encoding="utf-8"))
        if args.apply:
            apply_dependencies(pyproject_file, requirements)
            print(f"Updated only the marked dependency list in {pyproject_file}")
        elif current != requirements:
            diff = difflib.unified_diff(
                [f"{item}\n" for item in current],
                [f"{item}\n" for item in requirements],
                fromfile="pyproject.toml (current)",
                tofile="hypercp/environment.yml (proposed)",
            )
            sys.stdout.writelines(diff)
            print("\nReview the diff, then rerun with --apply to update dependencies.")
            return 1
        else:
            print("Project dependencies match hypercp/environment.yml.")

        if args.sync or args.test:
            _run_sync(project_root)
        if args.test:
            _run_sample_data_test(project_root)
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Dependency update failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
