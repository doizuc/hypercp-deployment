import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.build_linux_wheels import build_linux_wheels


class LinuxWheelBuilderTests(unittest.TestCase):
    def test_build_stages_outputs_and_requires_explicit_overwrite(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_directory = Path(temporary_directory) / "wheels"
            generation = 0

            def fake_builder(command, cwd, check):
                nonlocal generation
                self.assertTrue(check)
                self.assertTrue(Path(cwd).is_dir())
                staging_directory = Path(command[command.index("-o") + 1])
                if "--package" in command:
                    filename = "ocdb-0.2.14-py3-none-any.whl"
                else:
                    filename = "j6s-1.0.2-py3-none-linux_x86_64.whl"
                (staging_directory / filename).write_bytes(
                    f"wheel generation {generation}".encode()
                )
                if "--allow-unverified-binary" in command:
                    generation += 1

            with patch("scripts.build_linux_wheels.subprocess.run", side_effect=fake_builder):
                initial_wheels = build_linux_wheels(output_directory)
                originals = {
                    wheel.name: wheel.read_bytes() for wheel in initial_wheels
                }
                with self.assertRaisesRegex(FileExistsError, "--overwrite"):
                    build_linux_wheels(output_directory)
                self.assertEqual(
                    {wheel.name: wheel.read_bytes() for wheel in initial_wheels},
                    originals,
                )
                replaced_wheels = build_linux_wheels(
                    output_directory, overwrite=True
                )

            self.assertEqual(
                {wheel.name for wheel in replaced_wheels},
                {
                    "ocdb-0.2.14-py3-none-any.whl",
                    "j6s-1.0.2-py3-none-linux_x86_64.whl",
                },
            )
            self.assertTrue(
                all(wheel.read_bytes() != originals[wheel.name] for wheel in replaced_wheels)
            )


if __name__ == "__main__":
    unittest.main()
