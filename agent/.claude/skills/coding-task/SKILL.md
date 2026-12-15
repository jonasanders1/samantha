---
name: coding-task
description: Use for ANY coding request (fix, build, change, refactor, review code in a repo). Creates a new Paradev worktree workspace and works there, never in the main checkout.
---

# Coding task

Coding always happens in a NEW Paradev worktree, never in the repo's main checkout.

1. Decide the work area (see <routing>: each one's Paradev project, repo and ticket tracker). If it's unclear,
   ask which one before doing anything.
   Find the project id: `paradev projects list --local --json` (name, repo, path, id). If it isn't a Paradev
   project yet, say so and ask before creating one.
   A ticket mentioned ("fix SKR-123", "issue 42") is read from that project's tracker first; link the branch/PR
   to it. Never put one work area's tickets in another one's tracker.
2. Pick a short branch name: `samantha/<what>` in kebab-case, e.g. `samantha/fix-flaky-tests`.
3. Either
   - hand it to a Paradev agent (preferred for bigger work, the user can watch it in Paradev):
     `paradev ws create --local --project <id> --name "<Task name>" --branch samantha/<what> --agent claude --prompt "<full instructions>" --json`
     then report the workspace name; or
   - do it yourself: `paradev ws create --local --project <id> --name "<Task name>" --branch samantha/<what> --json`,
     read the workspace path from the JSON (`paradev ws get <id> --local --json` if needed), and work ONLY
     inside that path.
4. Run the project's tests before saying it's done. Commit on the branch. Push / open a PR only if the user
   asked for it.
5. Final spoken summary: what changed, test result, branch name.

Never edit files in the project's main checkout path, never switch its branch, never push to main.

## Deleting
Never delete files, branches or worktrees without first saying exactly what will go and getting a spoken yes (cleanup after a task included).
