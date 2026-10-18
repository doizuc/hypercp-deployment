"""End-to-end conversion tests against the latest upstream Conda packages."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from conda_to_wheel.conda_to_wheel import convert, download_conda_package
from conda_to_wheel.packages.j6s import host_subdir, build_j6s


class PackageConversionTests(unittest.TestCase):
    """Build wheels from upstream packages and install them with uv."""

    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.root = Path(self.temporary_directory.name)
        self.uv = shutil.which('uv')
        if self.uv is None:
            self.skipTest('uv is required for package installation checks')

    def install_with_uv(self, wheel: Path) -> None:
        environment = self.root / 'venv'
        subprocess.run(
            [self.uv, 'venv', '--python', sys.executable, str(environment)],
            check=True,
        )
        python = environment / ('Scripts/python.exe' if sys.platform == 'win32' else 'bin/python')
        subprocess.run(
            [self.uv, 'pip', 'install', '--python', str(python), '--no-deps', str(wheel)],
            check=True,
        )

    def test_ocdb_client(self):
        archive = download_conda_package('ocdb', 'ocdb-client')
        self.addCleanup(archive.unlink, missing_ok=True)
        wheel = convert(archive, self.root / 'wheels')
        self.install_with_uv(wheel)

    def test_j6s(self):
        subdir = host_subdir()
        if subdir is None:
            self.skipTest('j6s is only supported on macOS, Linux, and 64-bit Windows')
        j6s_archive = download_conda_package('conda-forge', 'j6s')
        sixs_archive = download_conda_package('conda-forge', 'sixs_json', subdir=subdir)
        self.addCleanup(j6s_archive.unlink, missing_ok=True)
        self.addCleanup(sixs_archive.unlink, missing_ok=True)
        # The current upstream binary requires libgfortran, so this verifies
        # wheel construction and installation only—not portable native runtime.
        wheel = build_j6s(
            j6s_archive, sixs_archive, subdir, self.root / 'wheels', allow_unverified=True
        )
        self.install_with_uv(wheel)
