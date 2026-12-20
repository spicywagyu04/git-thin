#!/usr/bin/env python3
"""Run the agent plugin's worktree hooks against a real git-thin binary and real Git."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
import unittest

REPOSITORY = Path(__file__).resolve().parent.parent
HOOKS = REPOSITORY / "plugin" / "hooks" / "hooks.json"
BINARY = None


class WorktreeHooks(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="git-thin plugin ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        tools = self.root / "tools"
        tools.mkdir()
        (tools / "git-thin").symlink_to(BINARY)
        self.env = {key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "CLAUDE_"))}
        self.env.update({
            "CARGO_HOME": str(self.root / "no-cargo"),
            "CLAUDE_PLUGIN_ROOT": str(REPOSITORY / "plugin"),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        self.path_without_thin = os.pathsep.join(
            entry for entry in self.env["PATH"].split(os.pathsep) if not (Path(entry) / "git-thin").exists()
        )
        self.env["PATH"] = os.pathsep.join([str(tools), self.path_without_thin])
        self.source = self.root / "my repo"
        self.source.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Plugin test")
        self.git("config", "user.email", "test@example.invalid")
        (self.source / "file").write_text("baseline\n")
        (self.source / ".gitignore").write_text("ignored\n")
        self.git("add", ".")
        self.git("commit", "-qm", "baseline")
        self.home = self.root / "my repo.worktrees"

    def git(self, *args, directory=None):
        return subprocess.run(
            ["git", *args], cwd=directory or self.source, env=self.env, check=True, capture_output=True, text=True
        ).stdout

    def managed(self):
        output = subprocess.run(
            ["git-thin", "--json", "list"], cwd=self.source, env=self.env, check=True, capture_output=True, text=True
        ).stdout
        return {entry["path"]: entry["state"] for entry in json.loads(output)["worktrees"]}

    def hook(self, event, env=None, **fields):
        command = json.loads(HOOKS.read_text())["hooks"][event][0]["hooks"][0]["command"]
        payload = {"hook_event_name": event, "cwd": str(self.source), **fields}
        return subprocess.run(
            ["/bin/sh", "-c", command], input=json.dumps(payload), env={**self.env, **(env or {})},
            cwd=self.source, capture_output=True, text=True, timeout=120,
        )

    def create(self, name, **kwargs):
        result = self.hook("WorktreeCreate", name=name, **kwargs)
        self.assertEqual(result.returncode, 0, result.stderr)
        return Path(result.stdout.splitlines()[-1])

    def test_create_returns_a_managed_worktree_on_its_own_branch(self):
        path = self.create("billing")
        self.assertEqual(path, self.home / "billing")
        self.assertEqual(self.managed(), {str(path): "ready"})
        self.assertEqual(self.git("branch", "--show-current", directory=path), "worktree-billing\n")
        self.assertEqual((path / "file").read_text(), "baseline\n")
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_reused_name_returns_the_existing_worktree_with_its_changes(self):
        path = self.create("again")
        (path / "file").write_text("work in progress\n")
        self.assertEqual(self.create("again"), path)
        self.assertEqual((path / "file").read_text(), "work in progress\n")

    def test_name_with_a_slash(self):
        path = self.create("team/task")
        self.assertEqual(path, self.home / "team" / "task")
        self.assertEqual(self.git("branch", "--show-current", directory=path), "worktree-team/task\n")

    def test_name_cannot_escape_the_worktree_directory(self):
        result = self.hook("WorktreeCreate", name="../../escape")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.home.exists())
        self.assertFalse((self.root.parent / "escape").exists())

    def test_parallel_creation_waits_for_the_lock(self):
        names = [f"agent-{number}" for number in range(6)]
        with ThreadPoolExecutor(len(names)) as pool:
            paths = list(pool.map(self.create, names))
        self.assertEqual(self.managed(), {str(path): "ready" for path in paths})
        self.assertEqual(len(set(paths)), len(names))

    def test_creation_from_a_linked_worktree_starts_at_its_commit(self):
        parent = self.create("parent")
        (parent / "file").write_text("parent commit\n")
        self.git("commit", "-qam", "parent work", directory=parent)
        child = self.create("child", cwd=str(parent))
        self.assertEqual(child, self.home / "child")
        self.assertEqual((child / "file").read_text(), "parent commit\n")

    def test_uncommitted_changes_fail_without_touching_them(self):
        (self.source / "file").write_text("uncommitted\n")
        result = self.hook("WorktreeCreate", name="dirty")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("staged or unstaged", result.stderr)
        self.assertIn("fallback_to_git", result.stderr)
        self.assertEqual((self.source / "file").read_text(), "uncommitted\n")
        self.assertFalse((self.home / "dirty").exists())

    def test_fallback_creates_an_ordinary_worktree_that_can_be_reused_and_removed(self):
        (self.source / "file").write_text("uncommitted\n")
        fallback = {"CLAUDE_PLUGIN_OPTION_FALLBACK_TO_GIT": "true"}
        path = self.create("dirty", env=fallback)
        self.assertEqual(self.managed(), {})
        self.assertEqual((path / "file").read_text(), "baseline\n")
        self.assertEqual((self.source / "file").read_text(), "uncommitted\n")
        self.assertEqual(self.create("dirty", env=fallback), path)
        (path / "untracked").write_text("keep\n")
        self.assertNotEqual(self.hook("WorktreeRemove", worktree_path=str(path)).returncode, 0)
        self.assertEqual((path / "untracked").read_text(), "keep\n")
        (path / "untracked").unlink()
        self.assertEqual(self.hook("WorktreeRemove", worktree_path=str(path)).returncode, 0)
        self.assertFalse(path.exists())

    def test_missing_executable_explains_how_to_install_it(self):
        result = self.hook("WorktreeCreate", name="missing", env={"PATH": self.path_without_thin})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cargo install", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_executable_is_found_in_the_cargo_directory(self):
        (self.root / "no-cargo" / "bin").mkdir(parents=True)
        (self.root / "no-cargo" / "bin" / "git-thin").symlink_to(BINARY)
        self.create("cargo", env={"PATH": self.path_without_thin})

    def test_remove_keeps_the_branch_and_cleans_up_empty_directories(self):
        path = self.create("team/done")
        (path / "file").write_text("finished\n")
        self.git("commit", "-qam", "finished", directory=path)
        for _ in range(2):
            result = self.hook("WorktreeRemove", worktree_path=str(path))
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.home.exists())
        self.assertEqual(self.git("show", "worktree-team/done:file"), "finished\n")
        self.assertEqual((self.source / "file").read_text(), "baseline\n")

    def test_remove_refuses_to_discard_work(self):
        path = self.create("busy")
        for name in ("file", "untracked", "ignored"):
            with self.subTest(name):
                (path / name).write_text("unsaved\n")
                result = self.hook("WorktreeRemove", worktree_path=str(path))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("uncommitted, untracked, or ignored", result.stderr)
                self.assertEqual((path / name).read_text(), "unsaved\n")
                (path / name).unlink()
                self.git("checkout", "-q", "--", ".", directory=path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    arguments, remaining = parser.parse_known_args()
    BINARY = arguments.binary.resolve(strict=True)
    unittest.main(argv=[sys.argv[0], *remaining])
