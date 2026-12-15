---
name: coding-task
description: Use for ANY coding request (fix, build, change, refactor, review code in a repo). Creates a new Paradev worktree workspace and works there, never in the main checkout.
---

# Coding task

Coding always happens in a NEW Paradev worktree, never in the repo's main checkout.

1. Decide the work area (see <routing>: each one's Paradev project, repo and ticket tracker). If it's unclear,
   ask which one before doing anything.
   Pick the machine: if the user has a dev VM / remote Paradev host (see the profile), coding runs THERE by
   default, not on this Mac. `paradev hosts list --json` gives the host id; `paradev projects list --host <id>
   --json` shows the projects set up on it. If the project is on that host, use `--host <id>` in every
   command below instead of `--local`. Use `--local` only when the project isn't on the host, or the user
   asks for this Mac.
   Find the project id in that list (name, repo, path, id). If it isn't a Paradev project yet, say so and
   ask before creating one.
   A ticket mentioned ("fix SKR-123", "issue 42") is read from that project's tracker first; link the branch/PR
   to it. Never put one work area's tickets in another one's tracker.
2. Pick a short branch name: `samantha/<what>` in kebab-case, e.g. `samantha/fix-flaky-tests`.
3. Either
   - hand it to a Paradev agent (preferred for bigger work, the user can watch it in Paradev):
     `paradev ws create --host <host id> --project <id> --name "<Task name>" --branch samantha/<what> --agent claude --prompt "<full instructions>" --json`
     (`--local` instead of `--host` only as above)
     then report the workspace name; or
   - do it yourself (only for a workspace on this Mac): `paradev ws create --local --project <id> --name
     "<Task name>" --branch samantha/<what> --json`, read the workspace path from the JSON, and work ONLY
     inside that path. Work on the VM is always handed to a Paradev agent there.
4. Run the project's tests before saying it's done. Commit on the branch. Push / open a PR only if the user
   asked for it, or the user's rules say how that repo ships (e.g. "push fixes straight to main": then push
   the worktree's commits to main, with no PR and no other branch). A PR always targets the repo's default
   branch, never whatever branch the main checkout happens to be on.
5. Final spoken summary: what changed, test result, branch name.

Never edit files in the project's main checkout path, never switch its branch, never push to main unless the
user's rules say that repo ships straight to main.

## Cleaning up when it's live
When a task's pull request is merged and the change is live, archive its worktree with
mcp__samantha__archive_merged_worktree (workspace id, host). It needs no yes: it checks itself that the PR is
merged, nothing is uncommitted or unmerged, and the build/deploy is live, and keeps the worktree (saying why)
otherwise. Check on finished tasks' workspaces when you look at the user's workers, and clean up the ones that
qualify. Report what was archived and what was kept.

## Deleting
Anything else (files, branches, other worktrees, a worktree the tool kept) is never deleted without first saying
exactly what will go and getting a spoken yes.
