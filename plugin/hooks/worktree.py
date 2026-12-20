#!/usr/bin/env python3
"""Back Claude Code's WorktreeCreate and WorktreeRemove events with git-thin."""

import contextlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

INSTALL = "cargo install --locked --git https://github.com/spicywagyu04/git-thin git-thin"
BUSY = "another git-thin operation is running"
# Shorter than the hook timeout in hooks.json, which would kill a creation midway.
BUSY_WAIT_SECONDS = 900


class HookError(Exception):
    pass


def git(directory, *args):
    result = subprocess.run(["git", "-C", str(directory), *args], capture_output=True, text=True)
    if result.returncode:
        raise HookError(result.stderr.strip())
    return result.stdout


def git_thin(directory, *args):
    # Apps launched from the Dock often lack Cargo's directory on PATH.
    cargo_bin = Path(os.environ.get("CARGO_HOME", "~/.cargo")).expanduser() / "bin"
    executable = shutil.which("git-thin", path=os.pathsep.join([os.environ.get("PATH", ""), str(cargo_bin)]))
    if executable is None:
        raise HookError(f"git-thin is not installed. Install it with: {INSTALL}")
    deadline = time.monotonic() + BUSY_WAIT_SECONDS
    while True:
        result = subprocess.run([executable, "--json", *args], cwd=directory, capture_output=True, text=True)
        if result.returncode == 0:
            return json.loads(result.stdout)
        try:
            error = json.loads(result.stdout)["error"]
        except (ValueError, KeyError):
            error = result.stderr.strip() or f"git-thin exited with status {result.returncode}"
        if BUSY not in error or time.monotonic() > deadline:
            raise HookError(error)
        time.sleep(0.2)


def main_checkout(directory):
    common = Path(git(directory, "rev-parse", "--path-format=absolute", "--git-common-dir")[:-1])
    if common.name == ".git":
        return common.parent
    return Path(git(directory, "rev-parse", "--show-toplevel")[:-1])


def is_worktree(checkout, path):
    return f"worktree {path}" in git(checkout, "worktree", "list", "--porcelain", "-z").split("\0")


def is_thin(checkout, path):
    return any(entry["path"] == str(path) for entry in git_thin(checkout, "list")["worktrees"])


def create(event):
    source = Path(git(event["cwd"], "rev-parse", "--show-toplevel")[:-1])
    checkout = main_checkout(source)
    branch = f"worktree-{event['name']}"
    git(source, "check-ref-format", "--branch", branch)
    path = checkout.with_name(f"{checkout.name}.worktrees") / event["name"]
    # Claude Code asks again for a worktree that exists when its name is reused.
    if path.is_dir() and is_worktree(checkout, path):
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        git_thin(source, "add", str(path), "--branch", branch, "--write", ".")
    except HookError as error:
        if os.environ.get("CLAUDE_PLUGIN_OPTION_FALLBACK_TO_GIT", "").lower() != "true":
            raise HookError(
                f"git-thin did not create a worktree: {error}\n"
                "Ask the user before committing or stashing their changes. To get an ordinary "
                "git worktree in this case, turn on the plugin's fallback_to_git option."
            ) from error
        git(source, "worktree", "add", "-b", branch, str(path), "HEAD")
    return path


def remove(event):
    path = Path(event["worktree_path"])
    if not path.exists():
        return
    checkout = main_checkout(path)
    if is_thin(checkout, path):
        git_thin(checkout, "remove", str(path))
    else:
        git(checkout, "worktree", "remove", str(path))
    with contextlib.suppress(OSError):
        os.removedirs(path.parent)


def main():
    event = json.load(sys.stdin)
    try:
        if event["hook_event_name"] == "WorktreeCreate":
            print(create(event))
        else:
            remove(event)
    except (HookError, OSError) as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
