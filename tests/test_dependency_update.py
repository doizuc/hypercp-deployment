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

if __name__ == "__main__":
    unittest.main()
