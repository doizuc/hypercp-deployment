import hashlib
import io
import json
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from hypercp_deployment.config import load_paths
from hypercp_deployment.resources import (
    MANIFEST_NAME,
    LookupTable,
    LookupTableError,
    ensure_lookup_tables,
)


class ResourceCacheTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.root = Path(self.temporary_directory.name).resolve()
        self.paths = load_paths(
            {
                "PATH_TO_SHARED": str(self.root / "shared"),
                "PATH_TO_LOCAL": str(self.root / "local"),
                "PATH_TO_LOOKUP_TABLES": str(self.root / "shared-luts"),
                "PATH_TO_LUT_CACHE": str(self.root / "cache"),
            },
            project_source_dir=self.root,
        )
        (self.paths.hypercp_source_dir / "Data").mkdir(parents=True)
        self.payload = b"small test lookup table\n"
        self.resource = LookupTable(
            filename="test-table.bin",
            url="https://example.invalid/test-table.bin",
            md5=hashlib.md5(self.payload, usedforsecurity=False).hexdigest(),
        )

    def test_download_is_verified_cached_and_reused(self):
        with patch(
            "hypercp_deployment.resources.urlopen",
            return_value=io.BytesIO(self.payload),
        ) as urlopen:
            first = ensure_lookup_tables(self.paths, (self.resource,))
            second = ensure_lookup_tables(self.paths, (self.resource,))

        cached_file = self.paths.node_local_lookup_cache_dir / self.resource.filename
        installed_link = (
            self.paths.hypercp_source_dir / "Data" / self.resource.filename
        )
        manifest = json.loads(
            (self.paths.node_local_lookup_cache_dir / MANIFEST_NAME).read_text()
        )

        self.assertEqual(urlopen.call_count, 1)
        self.assertEqual(first[self.resource.filename], cached_file)
        self.assertEqual(second[self.resource.filename], cached_file)
        self.assertEqual(cached_file.read_bytes(), self.payload)
        self.assertTrue(installed_link.is_symlink())
        self.assertEqual(installed_link.resolve(), cached_file)
        self.assertEqual(
            manifest["resources"][self.resource.filename]["version"],
            self.resource.md5,
        )

    def test_shared_copy_seeds_cache_without_network_download(self):
        shared_copy = (
            self.paths.shared_lookup_table_dir / self.resource.filename
        )
        shared_copy.parent.mkdir(parents=True)
        shared_copy.write_bytes(self.payload)

        with patch("hypercp_deployment.resources.urlopen") as urlopen:
            ensure_lookup_tables(self.paths, (self.resource,))

        cached_file = self.paths.node_local_lookup_cache_dir / self.resource.filename
        self.assertFalse(urlopen.called)
        self.assertEqual(cached_file.read_bytes(), self.payload)

    def test_concurrent_initialization_downloads_once(self):
        calls = 0
        calls_lock = threading.Lock()

        def download(url, timeout):
            nonlocal calls
            self.assertEqual(url, self.resource.url)
            self.assertEqual(timeout, 60)
            with calls_lock:
                calls += 1
            time.sleep(0.05)
            return io.BytesIO(self.payload)

        with patch("hypercp_deployment.resources.urlopen", side_effect=download):
            with ThreadPoolExecutor(max_workers=4) as executor:
                results = list(
                    executor.map(
                        lambda _: ensure_lookup_tables(
                            self.paths, (self.resource,)
                        ),
                        range(4),
                    )
                )

        self.assertEqual(calls, 1)
        self.assertTrue(
            all(result[self.resource.filename].is_file() for result in results)
        )

    def test_interrupted_download_leaves_no_partial_cache_and_can_retry(self):
        class InterruptedResponse:
            def __init__(self):
                self.reads = 0

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                return False

            def read(self, _size=-1):
                self.reads += 1
                if self.reads == 1:
                    return b"partial"
                raise OSError("simulated interrupted transfer")

        with patch(
            "hypercp_deployment.resources.urlopen",
            return_value=InterruptedResponse(),
        ):
            with self.assertRaisesRegex(OSError, "interrupted"):
                ensure_lookup_tables(self.paths, (self.resource,))

        cache_dir = self.paths.node_local_lookup_cache_dir
        self.assertFalse((cache_dir / self.resource.filename).exists())
        self.assertEqual(list(cache_dir.glob("*.part")), [])

        with patch(
            "hypercp_deployment.resources.urlopen",
            return_value=io.BytesIO(self.payload),
        ):
            ensure_lookup_tables(self.paths, (self.resource,))
        self.assertEqual(
            (cache_dir / self.resource.filename).read_bytes(), self.payload
        )

    def test_checksum_failure_does_not_publish_or_link_file(self):
        wrong_resource = LookupTable(
            filename=self.resource.filename,
            url=self.resource.url,
            md5="0" * 32,
        )
        with patch(
            "hypercp_deployment.resources.urlopen",
            return_value=io.BytesIO(self.payload),
        ):
            with self.assertRaises(LookupTableError):
                ensure_lookup_tables(self.paths, (wrong_resource,))

        self.assertFalse(
            (
                self.paths.node_local_lookup_cache_dir
                / wrong_resource.filename
            ).exists()
        )
        self.assertFalse(
            (
                self.paths.hypercp_source_dir
                / "Data"
                / wrong_resource.filename
            ).exists()
        )

    def test_invalid_existing_hypercp_file_is_preserved(self):
        data_file = self.paths.hypercp_source_dir / "Data" / self.resource.filename
        data_file.write_bytes(b"user data that must not be replaced")
        with patch(
            "hypercp_deployment.resources.urlopen",
            return_value=io.BytesIO(self.payload),
        ):
            with self.assertRaisesRegex(LookupTableError, "preserving it"):
                ensure_lookup_tables(self.paths, (self.resource,))

        self.assertEqual(
            data_file.read_bytes(), b"user data that must not be replaced"
        )

    def test_catalog_uses_upstream_filenames_and_md5_versions(self):
        from hypercp_deployment.resources import LOOKUP_TABLES

        self.assertEqual(
            {
                resource.filename: resource.md5
                for resource in LOOKUP_TABLES
            },
            {
                "Zhang_rho_db_expanded.mat": "e4c155f8ce92dcfa012a450a56b64e28",
                "Z17_LUT_40.nc": "d9197436125f97c3bd8f00c6ee0185be",
                "Z17_LUT_30.nc": "988cc08446dd00d689280397f2faa672",
            },
        )


class WorkerResourceSchedulingTests(unittest.TestCase):
    def test_initializes_each_live_node_and_skips_dead_nodes(self):
        from hypercp_deployment import distributed

        class FakeRemoteFunction:
            def __init__(self):
                self.targets = []
                self.current_target = None
                self.current_soft_affinity = None

            def options(self, *, scheduling_strategy):
                self.current_target = scheduling_strategy.node_id
                self.current_soft_affinity = scheduling_strategy.soft
                return self

            def remote(self):
                self.targets.append(
                    (self.current_target, self.current_soft_affinity)
                )
                return self.current_target

        fake_remote = FakeRemoteFunction()
        nodes = [
            {"Alive": True, "NodeID": "a" * 56},
            {"Alive": False, "NodeID": "b" * 56},
            {"Alive": True, "NodeID": "c" * 56},
        ]
        with (
            patch("hypercp_deployment.distributed.ray.nodes", return_value=nodes),
            patch("hypercp_deployment.distributed.ray.get") as ray_get,
            patch.object(
                distributed, "_initialize_worker_resources", fake_remote
            ),
        ):
            distributed.initialize_resources_on_available_nodes()

        self.assertEqual(
            fake_remote.targets,
            [("a" * 56, True), ("c" * 56, True)],
        )
        ray_get.assert_called_once_with(["a" * 56, "c" * 56])

    def test_fails_explicitly_when_no_ray_nodes_are_alive(self):
        from hypercp_deployment import distributed

        with patch("hypercp_deployment.distributed.ray.nodes", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "No live Ray nodes"):
                distributed.initialize_resources_on_available_nodes()


if __name__ == "__main__":
    unittest.main()
