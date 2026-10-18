import lzma
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hypercp_deployment.config import load_paths
from hypercp_deployment.processing import (
    FilenameConvention,
    discover_raw_files,
    get_anc,
    process_raw_file,
    uncompress_raw_file,
)


class ProcessingTests(unittest.TestCase):
    @staticmethod
    def make_paths(root: Path):
        return load_paths(
            {
                "PATH_TO_SHARED": str(root / "shared"),
                "PATH_TO_LOCAL": str(root / "local"),
            },
            project_source_dir=root,
        )

    def test_filename_convention_and_input_discovery(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            paths = self.make_paths(root)
            deployment_dir = paths.raw_data_dir / "007"
            deployment_dir.mkdir(parents=True)
            expected = deployment_dir / "SAS_20261017_204000.mlb.xz"
            expected.touch()
            (deployment_dir / "not-a-raw-file.mlb.xz.bak").touch()

            raw_files = discover_raw_files(7, paths)
            filename = FilenameConvention(raw_files[0])

            self.assertEqual(raw_files, [expected])
            self.assertEqual(filename.deployment_id, 7)
            self.assertEqual(filename.deployment_dirname, "007")
            self.assertEqual(filename.raw_uncompressed_filename, "SAS_20261017_204000.mlb")

    def test_uncompress_creates_node_local_parent_directory(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            paths = self.make_paths(root)
            raw_dir = paths.raw_data_dir / "007"
            raw_dir.mkdir(parents=True)
            raw_file = raw_dir / "SAS_20261017_204000.mlb.xz"
            with lzma.open(raw_file, "wb") as compressed:
                compressed.write(b"raw payload")

            result = uncompress_raw_file(FilenameConvention(raw_file), paths)

            self.assertEqual(
                result,
                paths.node_local_work_dir
                / "007"
                / "L0"
                / "SAS_20261017_204000.mlb",
            )
            self.assertIsNotNone(result)
            assert result is not None
            self.assertEqual(result.read_bytes(), b"raw payload")

    def test_missing_optional_ancillary_is_not_an_error(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            paths = self.make_paths(root)
            raw_file = root / "raw" / "007" / "SAS_20261017_204000.mlb.xz"

            self.assertIsNone(get_anc(FilenameConvention(raw_file), paths))

    def test_processing_does_not_change_cwd_and_collects_deployment_outputs(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            paths = self.make_paths(root)
            raw_dir = paths.raw_data_dir / "007"
            config_dir = paths.configuration_dir / "007"
            raw_dir.mkdir(parents=True)
            config_dir.mkdir(parents=True)
            raw_file = raw_dir / "SAS_20261017_204000.mlb.xz"
            with lzma.open(raw_file, "wb") as compressed:
                compressed.write(b"raw payload")
            config_file = config_dir / "instrument.cfg"
            config_file.touch()
            original_cwd = Path.cwd()

            def fake_command(*args, **kwargs):
                (
                    config,
                    input_level,
                    input_file,
                    output_dir,
                    output_level,
                    ancillary_file,
                ) = args
                self.assertEqual(config, config_file)
                self.assertEqual(input_level, "RAW")
                self.assertEqual(input_file.name, "SAS_20261017_204000.mlb")
                self.assertEqual(output_level, "L2")
                self.assertIsNone(ancillary_file)
                self.assertTrue(kwargs["processMultiLevel"])
                seabass_dir = output_dir / "L2" / "SeaBASS"
                seabass_dir.mkdir(parents=True, exist_ok=True)
                (seabass_dir / "SAS_20261017_204000_L2.hdf").write_text("hdf")
                (seabass_dir / "SAS_20261017_204000_L2_report.sb").write_text("sb")
                report_dir = output_dir / "Reports"
                report_dir.mkdir(parents=True, exist_ok=True)
                (report_dir / "SAS_20261017_204000_L2_fail.pdf").write_text("report")

            with patch(
                "hypercp_deployment.processing._load_hypercp_command",
                return_value=fake_command,
            ):
                result = process_raw_file(raw_file, paths)

            self.assertEqual(result, "Success")
            self.assertEqual(Path.cwd(), original_cwd)
            self.assertTrue(
                (
                    paths.output_data_dir
                    / "007"
                    / "L2"
                    / "SAS_20261017_204000_L2.hdf"
                ).is_file()
            )
            self.assertTrue(
                (
                    paths.output_data_dir
                    / "007"
                    / "L2"
                    / "SeaBASS"
                    / "SAS_20261017_204000_L2_report.sb"
                ).is_file()
            )
            self.assertTrue(
                (
                    paths.output_data_dir
                    / "007"
                    / "Reports"
                    / "SAS_20261017_204000_L2_fail.pdf"
                ).is_file()
            )


if __name__ == "__main__":
    unittest.main()
