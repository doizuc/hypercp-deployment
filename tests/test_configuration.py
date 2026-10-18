import tempfile
import unittest
from pathlib import Path

from hypercp_deployment.config import load_paths


class ConfigurationTests(unittest.TestCase):
    def test_defaults_are_rooted_and_keep_shared_paths_distinct(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory).resolve()
            paths = load_paths(
                environ={"PATH_TO_SHARED": str(root / "shared")},
                project_source_dir=root,
            )

            self.assertEqual(paths.project_source_dir, root)
            self.assertEqual(paths.hypercp_source_dir, root / "hypercp")
            self.assertEqual(paths.configuration_dir, root / "shared/configurations")
            self.assertEqual(paths.ancillary_data_dir, root / "shared/ancillaries")
            self.assertNotEqual(paths.configuration_dir, paths.ancillary_data_dir)
            self.assertEqual(paths.raw_data_dir, root / "shared/raw")
            self.assertEqual(paths.output_data_dir, root / "shared/hypercp_out")
            self.assertEqual(paths.shared_wheels_dir, root / "shared/wheels")
            self.assertEqual(
                paths.shared_lookup_table_dir, root / "shared/lookup_tables"
            )
            self.assertEqual(paths.node_local_work_dir, paths.node_local_root / "wk")
            self.assertEqual(
                paths.node_local_lookup_cache_dir,
                Path.home()
                / ".cache"
                / "hypercp-deployment"
                / "lookup_tables",
            )

    def test_environment_overrides_are_resolved_independently(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory).resolve()
            overrides = {
                "PATH_TO_SHARED": str(root / "nfs"),
                "HYPERCP_SOURCE_DIR": "upstream",
                "PATH_TO_CFG": "cfg",
                "PATH_TO_ANC": str(root / "anc"),
                "PATH_TO_LOCAL": "local",
                "PATH_TO_WK": str(root / "work"),
                "PATH_TO_WHEELS": "custom-wheels",
                "PATH_TO_LOOKUP_TABLES": "shared-luts",
                "PATH_TO_LUT_CACHE": "cached-luts",
            }
            paths = load_paths(overrides, project_source_dir=root)

            self.assertEqual(paths.hypercp_source_dir, root / "upstream")
            self.assertEqual(paths.configuration_dir, root / "cfg")
            self.assertEqual(paths.ancillary_data_dir, root / "anc")
            self.assertEqual(paths.node_local_work_dir, root / "work")
            self.assertEqual(paths.shared_wheels_dir, root / "custom-wheels")
            self.assertEqual(paths.shared_lookup_table_dir, root / "shared-luts")
            self.assertEqual(paths.node_local_lookup_cache_dir, root / "cached-luts")

    def test_project_root_can_be_overridden_for_installed_runtime(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory).resolve()
            paths = load_paths({"HYPERCP_PROJECT_DIR": str(root)})

            self.assertEqual(paths.project_source_dir, root)
            self.assertEqual(paths.hypercp_source_dir, root / "hypercp")


if __name__ == "__main__":
    unittest.main()
