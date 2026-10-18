from importlib import import_module
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

_ray_packaging = import_module("ray._private.runtime_env.packaging")
get_excludes_from_ignore_files = getattr(
    _ray_packaging, "get_excludes_from_ignore_files"
)
get_uri_for_directory = getattr(_ray_packaging, "get_uri_for_directory")
zip_ray_working_directory = getattr(_ray_packaging, "_zip_files")
ray_constants = import_module("ray._private.ray_constants")


class RayWorkingDirectoryIgnoreTests(unittest.TestCase):
    def test_required_sources_are_included_and_large_or_dev_files_excluded(self):
        project_root = Path(__file__).resolve().parents[1]
        exclude_matches = get_excludes_from_ignore_files(
            project_root, include_gitignore=True
        )

        def is_excluded(relative_path: str) -> bool:
            candidate = project_root / relative_path
            return any(matches(candidate) for matches in exclude_matches)

        for required_path in (
            "hypercp/Main.py",
            "src/hypercp_deployment/processing.py",
            "pyproject.toml",
            "uv.lock",
        ):
            with self.subTest(path=required_path):
                self.assertFalse(is_excluded(required_path))

        for excluded_path in (
            "conda_to_wheel/conda_to_wheel.py",
            "tests/test_processing.py",
            "wheels/j6s-1.0.2-py3-none-linux_x86_64.whl",
            "hypercp/Data/Zhang_rho_db_expanded.mat",
            "hypercp/Data/Z17_LUT_40.nc",
            "hypercp/Data/Z17_LUT_30.nc",
        ):
            with self.subTest(path=excluded_path):
                self.assertTrue(is_excluded(excluded_path))

    def test_ray_packages_required_files_and_ignores_excluded_changes(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / ".rayignore").write_text(
                "tests/\nconda_to_wheel/\nlarge-resource.dat\n",
                encoding="utf-8",
            )
            (root / ".gitignore").write_text(".venv/\n", encoding="utf-8")
            required_files = {
                "pyproject.toml": "[project]\n",
                "uv.lock": "version = 1\n",
                "hypercp/Main.py": "def run(): return True\n",
                "src/hypercp_deployment/processing.py": "def process(): return True\n",
            }
            for relative_path, contents in required_files.items():
                target = root / relative_path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(contents, encoding="utf-8")
            for relative_path in (
                "tests/test_only.py",
                "conda_to_wheel/builder.py",
                "large-resource.dat",
                ".venv/marker",
            ):
                target = root / relative_path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("initial", encoding="utf-8")

            initial_uri = get_uri_for_directory(str(root), include_gitignore=True)
            archive = root.parent / f"{root.name}-ray-package.zip"
            try:
                zip_ray_working_directory(
                    str(root),
                    excludes=[],
                    output_path=str(archive),
                    include_gitignore=True,
                )
                with ZipFile(archive) as package:
                    members = set(package.namelist())
                self.assertTrue(set(required_files).issubset(members))
                self.assertFalse(
                    any(
                        member.startswith(("tests/", "conda_to_wheel/", ".venv/"))
                        or member == "large-resource.dat"
                        for member in members
                    )
                )
            finally:
                archive.unlink(missing_ok=True)

            (root / "large-resource.dat").write_text(
                "changed excluded resource", encoding="utf-8"
            )
            self.assertEqual(
                initial_uri,
                get_uri_for_directory(str(root), include_gitignore=True),
            )

            (root / "src/hypercp_deployment/processing.py").write_text(
                "def process(): return False\n",
                encoding="utf-8",
            )
            self.assertNotEqual(
                initial_uri,
                get_uri_for_directory(str(root), include_gitignore=True),
            )

    def test_ray_builtin_excludes_include_venvs_and_bytecode(self):
        self.assertTrue(
            {".venv", "venv", "__pycache__"}.issubset(
                set(ray_constants.get_runtime_env_default_excludes())
            )
        )


if __name__ == "__main__":
    unittest.main()
