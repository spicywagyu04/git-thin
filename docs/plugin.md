# Agent plugin

The plugin in `plugin/` lets Claude Code and Codex create thin worktrees without being told how. It contains a skill for both agents and two Claude Code hooks. It does not install Git hooks or change Git configuration.

## Requirements

- The `git-thin` executable, on `PATH` or in Cargo's binary directory. The plugin does not include it. Until a release exists, build it with Rust 1.89 or later:

  ```sh
  cargo install --locked --git https://github.com/spicywagyu04/sailfish git-thin
  ```

- Python 3.9 or later as `python3`, for the Claude Code hooks.
- A repository and filesystem that `git thin doctor` accepts.

The [README](../README.md#use-with-coding-agents) has the plugin install commands.

## What changes in Claude Code

`claude --worktree`, the `EnterWorktree` tool, and subagents with `isolation: "worktree"` create their worktrees with `git thin`. For a repository at `projects/app`, a worktree named `billing` is created at `projects/app.worktrees/billing` on the branch `worktree-billing`.

This differs from Claude Code's own worktrees in these ways:

| | Claude Code default | With this plugin |
| --- | --- | --- |
| Location | `.claude/worktrees/` in the repository | `REPO.worktrees/` next to the repository, because `git thin` requires a destination outside it |
| Starting commit | The remote's default branch, unless configured | The current `HEAD` |
| Uncommitted changes in the source | Allowed | Creation fails |
| `.worktreeinclude` | Copies the listed ignored files | Not supported |
| Removal | Deletes the directory, including ignored files | Refuses if uncommitted, untracked, or ignored files remain |
| Branch after removal | Deleted | Kept, so the same name cannot be reused until you delete the branch |

The hooks declare the whole repository as the editing scope. To check a narrower scope, have the agent run `git thin add` with explicit `--write` paths.

Creations run one at a time in each repository. When several subagents start together, each hook waits for its turn, for up to 15 minutes.

Claude Code keeps the worktrees of finished subagents. List them with `git thin list` and remove them with `git thin remove PATH`.

### When a worktree cannot be created

By default the hook fails and shows the reason. It does not fall back to a full checkout, because Claude Code hides messages from hooks that succeed and you would not know that the files were copied.

To get an ordinary `git worktree` instead, turn on `fallback_to_git` in `/plugin configure git-thin@sailfish`. Consider it if you often start agents with uncommitted changes, or work in repositories that use submodules or Git LFS.

To use the plugin in one repository only, install it with `--scope local`.

`claude --worktree --tmux` does not run plugin hooks, so it creates an ordinary worktree.

## Codex

Codex has no worktree hooks. It uses the skill, and runs `git thin` when a task calls for a separate worktree.

Codex's `workspace-write` sandbox blocks `git thin add`, because the command writes to `.git` and next to the repository. The same sandbox blocks `git worktree add`. Approve the command when Codex asks, or allow both locations in `~/.codex/config.toml`:

```toml
[sandbox_workspace_write]
writable_roots = ["/path/to/projects", "/path/to/projects/app/.git"]
```

This lets every sandboxed command write to those directories, including Git hooks and configuration in `.git`.
