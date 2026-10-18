import platform
import shutil
import subprocess
import sys
import unittest
from pathlib import Path


@unittest.skipUnless(
    sys.platform.startswith("linux") and platform.machine().lower() == "x86_64",
    "native compatibility test requires Linux x86-64",
)
class J6sNativeCompatibilityTests(unittest.TestCase):
    def test_bundled_sixs_executable_and_shared_libraries(self):
        import j6s

        package_file = j6s.__file__
        if package_file is None:
            self.fail("Could not locate the installed j6s package")
        executable = Path(package_file).resolve().parent / "bin" / "sixs_json"
        self.assertTrue(executable.is_file(), f"Missing bundled executable: {executable}")
        self.assertTrue(executable.stat().st_mode & 0o111, "sixs_json is not executable")
        self.assertEqual(executable.read_bytes()[:4], b"\x7fELF")

        ldd = shutil.which("ldd")
        if ldd is None:
            self.fail("ldd is required to verify native shared libraries")
        result = subprocess.run(
            [str(ldd), str(executable)],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        self.assertEqual(
            result.returncode,
            0,
            f"ldd failed for {executable}:\n{result.stdout}\n{result.stderr}",
        )
        self.assertNotIn(
            "not found",
            result.stdout,
            f"Unresolved shared library for {executable}:\n{result.stdout}",
        )

        model_output = j6s.SixS().test()
        self.assertIsInstance(model_output, dict)
        self.assertTrue(model_output, "sixs_json returned an empty result")
        self.assertIn("percent_of_direct_solar_irradiance_at_target", model_output)


if __name__ == "__main__":
    unittest.main(verbosity=2)
