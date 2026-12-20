---
name: thin-worktrees
description: Creates, checks, and removes isolated Git worktrees that share unchanged file data on disk, using `git thin`. Use when work should happen in a separate worktree or checkout, when several agents or tasks need parallel checkouts of one repository, or when the user mentions thin worktrees or git-thin.
---

# Thin worktrees

`git thin` creates a real linked worktree on a new branch. It clones files with filesystem copy-on-write, so unchanged files take almost no extra disk space. Use it in place of `git worktree add`.

In Claude Code, this plugin already makes `claude --worktree`, the `EnterWorktree` tool, and subagents with `isolation: "worktree"` use `git thin`. Use the commands below in other agents, or when you want to declare a narrower editing scope than the whole repository.

## Create

Run these from the repository. Replace `REPO` with the name of its directory.

```sh
git thin --json doctor
mkdir -p ../REPO.worktrees
git thin --json add ../REPO.worktrees/NAME --branch BRANCH --write PATH
```

- The destination must be outside the repository, on the same filesystem, and must not exist.
- `BRANCH` must be new. It starts at the current commit.
- Pass `--write` once for each file or directory you expect to change. Paths are relative to the repository root. Globs are not supported. `--write .` covers the whole repository.
- Ignored and untracked files, such as `.env` and `node_modules`, are not copied.

Then work in the new directory with ordinary Git commands.

## Check before you hand off

```sh
git thin --json check ../REPO.worktrees/NAME
```

Exit code 0 means every change is in scope. Exit code 1 lists the changes outside it. Exit code 2 means the check did not complete, so do not report it as passed. If the user agrees to a wider scope, run `git thin scope add WORKTREE PATH`. The scope does not block writes.

## Remove

Remove a worktree only when the user asks for it. The branch and its commits are kept.

```sh
git thin --json remove ../REPO.worktrees/NAME
```

Removal refuses if there are uncommitted, untracked, or ignored files. Show the user what is there instead of deleting it.

## When a command fails

Errors are in the `error` field of the JSON output, with exit code 2.

- **`git: 'thin' is not a git command`.** The executable is not installed. Offer to run `cargo install --locked --git https://github.com/spicywagyu04/git-thin git-thin`, which needs Rust 1.89 or later.
- **Uncommitted changes in the source.** Ask the user what to do. Do not commit or stash their work yourself.
- **Another operation is running.** Wait a moment and run the same command again.
- **`Operation not permitted` in a sandbox.** The command writes to the repository's `.git` directory and next to the repository. Request approval to run it outside the sandbox.
- **Unsupported repository or filesystem.** Tell the user why, and offer an ordinary `git worktree add`, which takes a full copy's worth of disk space.
- **Interrupted creation.** Run `git thin --json recover --dry-run` and show the user the result before you recover.
