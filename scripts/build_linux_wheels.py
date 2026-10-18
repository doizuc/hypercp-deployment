#!/usr/bin/env python3
"""Build Linux custom wheels into the configured shared wheel directory."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "src"
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

from hypercp_deployment.config import load_paths  # noqa: E402


def build_linux_wheels(output_directory: Path, *, overwrite: bool = False) -> list[Path]:
    output_directory = output_directory.expanduser().resolve()
    output_directory.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(
        prefix=".hypercp-wheel-build-", dir=output_directory
    ) as temporary_directory:
        staging_directory = Path(temporary_directory)
        commands = (
            [
                sys.executable,
                "-m",
                "conda_to_wheel.conda_to_wheel",
                "--channel",
                "ocdb",
                "--package",
                "ocdb-client",
                "-o",
                str(staging_directory),
            ],
            [
                sys.executable,
                "-m",
                "conda_to_wheel.packages.j6s",
                "--subdir",
                "linux-64",
                "-o",
                str(staging_directory),
                "--allow-unverified-binary",
            ],
        )
        for command in commands:
            subprocess.run(command, cwd=PROJECT_ROOT, check=True)

        built_wheels = sorted(staging_directory.glob("*.whl"))
        if not built_wheels:
            raise RuntimeError("Wheel builders completed without creating wheel files")

        destinations = [output_directory / wheel.name for wheel in built_wheels]
        existing = [path for path in destinations if path.exists()]
        if existing and not overwrite:
            names = "\n".join(f"  {path}" for path in existing)
            raise FileExistsError(
                "Refusing to overwrite existing wheel artifacts. Review them and "
                f"rerun with --overwrite if replacement is intended:\n{names}"
            )

        published: list[Path] = []
        for source, destination in zip(built_wheels, destinations):
            if overwrite:
                os.replace(source, destination)
            else:
                os.link(source, destination)
                source.unlink()
            published.append(destination)

    return published


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=load_paths().shared_wheels_dir,
        help="Wheel output directory (default: configured shared wheel directory).",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace same-named existing wheels after reviewing the artifacts.",
    )
    args = parser.parse_args(argv)

    try:
        wheels = build_linux_wheels(args.output_dir, overwrite=args.overwrite)
    except subprocess.CalledProcessError as error:
        print(
            f"Wheel build command failed with exit code {error.returncode}: "
            f"{error.cmd}",
            file=sys.stderr,
        )
        return error.returncode or 1
    except (FileExistsError, OSError, RuntimeError) as error:
        print(f"Wheel build failed: {error}", file=sys.stderr)
        return 1

    print("\nPublished wheels:")
    for wheel in wheels:
        print(f"  {wheel} ({wheel.stat().st_size:,} bytes)")
    print(
        "\nWARNING: j6s was built with --allow-unverified-binary. "
        "Run tests/test_j6s_native.py on Linux before treating it as validated."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
