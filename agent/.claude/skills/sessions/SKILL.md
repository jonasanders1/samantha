---
name: sessions
description: Use when the user asks about their Claude Code sessions, Paradev workspaces/agents, or Samantha's own background tasks (what's running, status, tell X to do Y).
---

# Sessions and tasks

- Samantha's own background tasks: mcp__samantha__list_tasks / task_status / message_task / cancel_task.
- Claude Code background sessions: mcp__samantha__list_claude_sessions, mcp__samantha__message_claude_session.
- Paradev: `paradev snapshot --local --json` (every workspace, its terminals and agents and their state);
  `paradev ws list --local --json`; the superset MCP tools (sessions_list, sessions_read, sessions_send,
  agents_list, agents_read).
- Messaging a session counts as sending a message: Samantha reads it back word for word first.
- Summarize in 1-2 spoken sentences: how many are running, which need attention.
