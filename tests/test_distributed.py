import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from hypercp_deployment import distributed


class RayOrchestrationTests(unittest.TestCase):
    @staticmethod
    def test_initializes_worker_resources_once_before_processing():
        task_ref = object()
        remote_function = Mock()
        remote_function.remote.return_value = task_ref

        with (
            patch.object(distributed, "initialize_resources_on_available_nodes") as init_workers,
            patch("hypercp_deployment.distributed.ray.is_initialized", return_value=False),
            patch("hypercp_deployment.distributed.ray.init") as ray_init,
            patch("hypercp_deployment.distributed.ray.shutdown") as ray_shutdown,
            patch("hypercp_deployment.distributed.ray.wait", return_value=([task_ref], [])),
            patch("hypercp_deployment.distributed.ray.get") as ray_get,
            patch("hypercp_deployment.distributed.tqdm", None),
        ):
            distributed._run_with_ray(
                remote_function,
                [Path("/shared/raw/001/SAS_20261017_204000.mlb.xz")],
                "auto",
                1,
            )

        init_workers.assert_called_once_with()
        ray_init.assert_called_once_with(address="auto")
        remote_function.remote.assert_called_once_with(
            "/shared/raw/001/SAS_20261017_204000.mlb.xz"
        )
        ray_get.assert_called_once_with(task_ref)
        ray_shutdown.assert_called_once_with()

    @staticmethod
    def test_empty_batch_does_not_initialize_worker_resources():
        with (
            patch.object(distributed, "initialize_resources_on_available_nodes") as init_workers,
            patch("hypercp_deployment.distributed.ray.is_initialized", return_value=False),
            patch("hypercp_deployment.distributed.ray.init"),
            patch("hypercp_deployment.distributed.ray.shutdown"),
            patch("hypercp_deployment.distributed.tqdm", None),
        ):
            distributed._run_with_ray(Mock(), [], None, 10)

        init_workers.assert_not_called()


if __name__ == "__main__":
    unittest.main()
