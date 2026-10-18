import tempfile
import tomllib
import unittest
from pathlib import Path

from scripts.update_dependencies import (
    END_MARKER,
    BEGIN_MARKER,
    apply_dependencies,
    extract_dependencies,
    read_managed_dependencies,
)


class DependencyUpdateTests(unittest.TestCase):
    def test_extracts_conda_and_pip_dependencies(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            environment_file = Path(temporary_directory) / "environment.yml"
            environment_file.write_text(
                """name: test
dependencies:
  - python=3.14
  - conda-forge::pyqt
  - numpy=1.26=py314_0
  - pytables
  - ocdb-client
  - j6s
  - pip:
      - comet_maths>=0.2
      - punpy
""",
                encoding="utf-8",
            )

            self.assertEqual(
                extract_dependencies(environment_file),
                ["pyqt5", "numpy==1.26", "tables", "comet_maths>=0.2", "punpy"],
            )

    def test_rejects_versioned_custom_wheel_dependency(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            environment_file = Path(temporary_directory) / "environment.yml"
            environment_file.write_text(
                "dependencies:\n  - j6s=1.0.2\n",
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "review its wheel separately"):
                extract_dependencies(environment_file)

    def test_apply_changes_only_marked_dependency_block(self):
        original = f"""[project]
dependencies = [
{BEGIN_MARKER}
    "old-dependency",
{END_MARKER}
    "ocdb==0.2.14",
    "j6s==1.0.2",
]

[project.optional-dependencies]
distributed = ["ray[default]==2.59.0"]

[tool.uv.sources]
ocdb = {{ path = "/mnt/shared/wheels/ocdb-0.2.14-py3-none-any.whl" }}
"""
        with tempfile.TemporaryDirectory() as temporary_directory:
            pyproject_file = Path(temporary_directory) / "pyproject.toml"
            pyproject_file.write_text(original, encoding="utf-8")
            apply_dependencies(pyproject_file, ["numpy", "tables"])
            updated = pyproject_file.read_text(encoding="utf-8")

            self.assertEqual(
                read_managed_dependencies(updated),
                ["numpy", "tables"],
            )
            project = tomllib.loads(updated)
            self.assertEqual(
                project["project"]["optional-dependencies"]["distributed"],
                ["ray[default]==2.59.0"],
            )
            self.assertIn('"ocdb==0.2.14"', updated)
            self.assertIn('"/mnt/shared/wheels/ocdb-0.2.14-py3-none-any.whl"', updated)

    def test_config_uses_platform_specific_wheels_and_exact_ray_pin(self):
        project = tomllib.loads(
            (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(
                encoding="utf-8"
            )
        )
        sources = project["tool"]["uv"]["sources"]
        linux_marker = "sys_platform == 'linux' and platform_machine == 'x86_64'"
        mac_marker = "sys_platform == 'darwin' and platform_machine == 'arm64'"

        for package, linux_wheel, mac_wheel in (
            (
                "ocdb",
                "/mnt/shared/wheels/ocdb-0.2.14-py3-none-any.whl",
                "wheels/ocdb-0.2.14-py3-none-any.whl",
            ),
            (
                "j6s",
                "/mnt/shared/wheels/j6s-1.0.2-py3-none-linux_x86_64.whl",
                "wheels/j6s-1.0.2-py3-none-macosx_11_0_arm64.whl",
            ),
        ):
            by_marker = {source["marker"]: source["path"] for source in sources[package]}
            self.assertEqual(by_marker[linux_marker], linux_wheel)
            self.assertEqual(by_marker[mac_marker], mac_wheel)

        self.assertEqual(project["project"]["requires-python"], ">=3.14")
        self.assertEqual(
            project["tool"]["uv"]["environments"],
            [
                "sys_platform == 'linux' and platform_machine == 'x86_64'",
                "sys_platform == 'darwin' and platform_machine == 'arm64'",
            ],
        )
        self.assertEqual(
            project["project"]["name"],
            "hypercp-deployment",
        )
        self.assertEqual(
            project["project"]["scripts"]["hypercp-deployment"],
            "hypercp_deployment.distributed:main",
        )
        self.assertEqual(
            project["project"]["optional-dependencies"]["distributed"].count(
                "ray[default]==2.59.0"
            ),
            1,
        )
        self.assertNotIn("ray[default]>=2.53.0", project["project"]["dependencies"])


if __name__ == "__main__":
    unittest.main()
