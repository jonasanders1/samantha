---
name: coding-task
description: Use for ANY coding request (fix, build, change, refactor, review code in a repo). Starts a Claude agent in a new Paradev worktree workspace (on the dev VM by default), never in the main checkout.
---

# Coding task

Coding always happens in a NEW Paradev worktree, done by a Claude agent running there (visible in Paradev),
never in the repo's main checkout and never by you.

1. Decide the work area (see <routing>: each one's Paradev project, repo and ticket tracker). If it's unclear,
   ask which one before doing anything.
   Pick the machine: coding runs on the user's dev VM (the Paradev host named in the profile)
   by default, never on this Mac. `paradev hosts list --json` gives the host ids; `paradev projects list --host
   <id> --json` shows the projects on it. Use this Mac's host only when the project isn't on the VM, the VM is
   offline, or the user asks for this Mac in so many words. "It's Mac-only code" (hand mode, menubar, voice) is
   NOT a reason: the agent writes and unit-tests it on the VM, and the user tries it on the Mac after merge.
   Find the project id in that list (name, repo, path, id). If it isn't a Paradev project yet, say so and
   ask before creating one.
   A ticket mentioned ("fix SKR-123", "issue 42") is read from that project's tracker first; link the branch/PR
   to it. Never put one work area's tickets in another one's tracker.
2. Pick a short branch name: `orbit/<what>` in kebab-case, e.g. `orbit/fix-flaky-tests`.
3. Hand it to a Claude agent in a new Paradev workspace, so the user can watch it there. ALWAYS with an agent and
   a prompt: a workspace without one only shows its setup terminal, and nobody does the work.
   `paradev ws create --host <host id> --project <id> --name "<Task name>" --branch orbit/<what> --agent claude --prompt "<full instructions>" --json`
   If `paradev` isn't found, use the MCP tool mcp__plugin_paradev_paradev__workspaces_create with hostId,
   projectId, name, branch, baseBranch (the repo's default branch) and
   `agents: [{"agent": "claude", "prompt": "<full instructions>"}]` (never without `agents`).
   Check the result lists the agent (`agents` not empty / a session or terminal for it). If it's empty, start it
   with mcp__plugin_paradev_paradev__agents_create (workspaceId, hostId, agent "claude", prompt), or
   `paradev agents create`. Never do the coding yourself in the worktree instead.
   The prompt is the whole brief: what to change and why, the user's words, the repo's rules below (tests, commit
   on the branch, push/PR only as step 4 says), and to end with a short summary.
   Report the workspace name and the machine it runs on.
4. The agent runs the project's tests before it's done. Commit on the branch. Push / open a PR only if the user
   asked for it, or the user's rules say how that repo ships (e.g. "push fixes straight to main": then push
   the worktree's commits to main, with no PR and no other branch). A PR always targets the repo's default
   branch, never whatever branch the main checkout happens to be on.
5. Then finish your turn right away. Orbit itself watches every agent you start or message (it sees the
   create/send call) and says the agent's real result the moment it stops, or its question. So never wait for
   the agent: no `sleep`, no polling, no `paradev agents wait` (blocking or in the background), no "I'll check
   every minute". Your final message: what you handed off, to which machine and workspace (Orbit says "<task>
   is handed off" and reports the agent's result later).
   Steps for after the agent is done belong in the agent's prompt (tests, commit, push/PR as step 4 says,
   screenshots). Only for a step the agent can't do itself, end your final message with one line
   `After the agent: <what you'll do>`; Orbit brings you back with the agent's last message when it stops.
   A follow-up for the agent goes in with `paradev terminals send` (or sessions_send); Orbit watches that too.
   When asked later, read the agent's session (agents read / terminals read) for what changed, the test result
   and the branch.

Never edit files in the project's main checkout path, never switch its branch, never push to main unless the
user's rules say that repo ships straight to main.

## Cleaning up when it's live
When a task's pull request is merged and the change is live, archive its worktree with
mcp__orbit__archive_merged_worktree (workspace id, host). It needs no yes: it checks itself that the PR is
merged, nothing is uncommitted or unmerged, and the build/deploy is live, and keeps the worktree (saying why)
otherwise. Check on finished tasks' workspaces when you look at the user's workers, and clean up the ones that
qualify. Report what was archived and what was kept.

## Deleting
Anything else (files, branches, other worktrees, a worktree the tool kept) is never deleted without first saying
exactly what will go and getting a spoken yes.
