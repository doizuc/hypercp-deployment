#!/usr/bin/env python3
"""Explicitly advance the HyperCP submodule to a remote dev or master commit."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
HYPERCP_PATH = PROJECT_ROOT / "hypercp"
EXPECTED_UPSTREAM = "github.com/nasa/hypercp"


def _run_git(*arguments: str, cwd: Path = PROJECT_ROOT) -> str:
    result = subprocess.run(
        ["git", *arguments],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def _normalize_git_url(url: str) -> str:
    normalized = url.strip().lower().removesuffix(".git")
    for prefix in ("https://", "ssh://", "git@"):
        if normalized.startswith(prefix):
            normalized = normalized[len(prefix):]
            break
    if normalized.startswith("github.com:"):
        normalized = "github.com/" + normalized[len("github.com:"):]
    return normalized


def _ensure_clean_submodule() -> None:
    if not HYPERCP_PATH.is_dir() or not (HYPERCP_PATH / ".git").exists():
        raise RuntimeError(
            "HyperCP submodule is not initialized; run "
            "`git submodule update --init -- hypercp` first."
        )

    status = _run_git(
        "-C",
        str(HYPERCP_PATH),
        "status",
        "--porcelain",
        "--untracked-files=all",
    )
    if status:
        raise RuntimeError(
            "Refusing to update a dirty HyperCP checkout. Review or preserve these "
            f"changes first:\n{status}"
        )

    remote_url = _run_git(
        "-C", str(HYPERCP_PATH), "remote", "get-url", "origin"
    )
    if _normalize_git_url(remote_url) != EXPECTED_UPSTREAM:
        raise RuntimeError(
            f"Unexpected HyperCP origin {remote_url!r}; expected "
            "https://github.com/nasa/hypercp."
        )


def update_hypercp(branch: str) -> tuple[str, str]:
    if branch not in {"dev", "master"}:
        raise ValueError("branch must be 'dev' or 'master'")
    _ensure_clean_submodule()

    _run_git(
        "-C",
        str(HYPERCP_PATH),
        "fetch",
        "--no-tags",
        "origin",
        branch,
    )
    target_revision = _run_git(
        "-C",
        str(HYPERCP_PATH),
        "rev-parse",
        "--verify",
        f"refs/remotes/origin/{branch}^{{commit}}",
    )
    current_revision = _run_git(
        "-C", str(HYPERCP_PATH), "rev-parse", "HEAD"
    )

    if current_revision != target_revision:
        _run_git(
            "-C",
            str(HYPERCP_PATH),
            "checkout",
            "--detach",
            target_revision,
        )
    return current_revision, target_revision


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--branch",
        choices=("dev", "master"),
        default="dev",
        help="Upstream branch to pin (default: dev).",
    )
    args = parser.parse_args(argv)

    try:
        old_revision, new_revision = update_hypercp(args.branch)
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        print(f"HyperCP update failed: {error}", file=sys.stderr)
        return 1

    if old_revision == new_revision:
        print(f"HyperCP is already at the latest fetched {args.branch} commit.")
    else:
        subject = _run_git(
            "-C",
            str(HYPERCP_PATH),
            "show",
            "-s",
            "--format=%h %s",
            new_revision,
        )
        print(
            f"Updated HyperCP ({args.branch}): {old_revision[:12]} -> "
            f"{new_revision[:12]} ({subject})"
        )
        print("The wrapper submodule pointer is not staged or committed.")
        print("Review it with: git diff --submodule -- hypercp")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
