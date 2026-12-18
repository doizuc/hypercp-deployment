from importlib import import_module
import unittest
from pathlib import Path

_ray_packaging = import_module("ray._private.runtime_env.packaging")
get_excludes_from_ignore_files = getattr(
    _ray_packaging, "get_excludes_from_ignore_files"
)


class RayWorkingDirectoryIgnoreTests(unittest.TestCase):
    def test_worker_sources_and_wheels_are_included_but_development_files_are_excluded(self):
        project_root = Path(__file__).resolve().parents[1]
        exclude_matches = get_excludes_from_ignore_files(
            project_root, include_gitignore=True
        )

        def is_excluded(relative_path: str) -> bool:
            candidate = project_root / relative_path
            return any(matches(candidate) for matches in exclude_matches)

        for required_path in (
            "hypercp/Main.py",
            "src/hypercp_deployment/distributed.py",
            "pyproject.toml",
            "uv.lock",
            "wheels/j6s-1.0.2-py3-none-linux_x86_64.whl",
        ):
            with self.subTest(path=required_path):
                self.assertFalse(is_excluded(required_path))

        for excluded_path in (
            "conda_to_wheel/conda_to_wheel.py",
            "tests/test_distributed.py",
            "runs/configs/socheongcho.toml",
            "hypercp/Data/Zhang_rho_db_expanded.mat",
            "hypercp/Data/Z17_LUT_40.nc",
            "hypercp/Data/Z17_LUT_30.nc",
        ):
            with self.subTest(path=excluded_path):
                self.assertTrue(is_excluded(excluded_path))


if __name__ == "__main__":
    unittest.main()
