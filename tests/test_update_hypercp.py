import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import update_hypercp


class UpdateHyperCPTests(unittest.TestCase):
    def test_normalizes_https_and_ssh_origin_urls(self):
        self.assertEqual(
            update_hypercp._normalize_git_url(
                "https://github.com/nasa/hypercp.git"
            ),
            "github.com/nasa/hypercp",
        )
        self.assertEqual(
            update_hypercp._normalize_git_url(
                "git@github.com:nasa/hypercp.git"
            ),
            "github.com/nasa/hypercp",
        )

    def test_refuses_uninitialized_or_dirty_checkout_before_fetch(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            submodule = Path(temporary_directory) / "hypercp"
            submodule.mkdir()
            (submodule / ".git").write_text("gitdir: ../.git/modules/hypercp")

            with (
                patch.object(update_hypercp, "HYPERCP_PATH", submodule),
                patch.object(
                    update_hypercp,
                    "_run_git",
                    return_value=" M Source/Main.py",
                ) as run_git,
            ):
                with self.assertRaisesRegex(RuntimeError, "dirty HyperCP checkout"):
                    update_hypercp._ensure_clean_submodule()

            self.assertEqual(run_git.call_count, 1)

    def test_updates_to_the_selected_remote_commit_without_staging(self):
        old_revision = "1" * 40
        new_revision = "2" * 40
        calls = []

        def fake_git(*arguments, cwd=update_hypercp.PROJECT_ROOT):
            self.assertEqual(cwd, update_hypercp.PROJECT_ROOT)
            calls.append(arguments)
            if arguments[0] == "-C" and arguments[2] == "rev-parse":
                revision = arguments[-1]
                if revision.startswith("refs/remotes/"):
                    return new_revision
                if revision == "HEAD":
                    return old_revision
            return ""

        with (
            patch.object(update_hypercp, "_ensure_clean_submodule"),
            patch.object(
                update_hypercp, "_run_git", side_effect=fake_git
            ) as run_git,
        ):
            result = update_hypercp.update_hypercp("master")

        self.assertEqual(result, (old_revision, new_revision))
        self.assertTrue(
            any(
                arguments[2:4] == ("fetch", "--no-tags")
                and arguments[-1] == "master"
                for arguments in calls
            )
        )
        self.assertIn(
            (
                "-C",
                str(update_hypercp.HYPERCP_PATH),
                "checkout",
                "--detach",
                new_revision,
            ),
            calls,
        )
        self.assertFalse(any("add" in arguments for arguments in calls))
        self.assertEqual(run_git.call_count, len(calls))


if __name__ == "__main__":
    unittest.main()
