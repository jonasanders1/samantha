---
name: sessions
description: Use when the user asks about their Claude Code sessions, Paradev workspaces/agents, or Orbit's own background tasks (what's running, status, tell X to do Y).
---

# Sessions and tasks

- Orbit's own background tasks: mcp__orbit__list_tasks / task_status / message_task / cancel_task.
- Claude Code background sessions: mcp__orbit__list_claude_sessions, mcp__orbit__message_claude_session.
- Paradev: `paradev snapshot --local --json` (every workspace, its terminals and agents and their state);
  `paradev ws list --local --json`; the superset MCP tools (sessions_list, sessions_read, sessions_send,
  agents_list, agents_read).
- Messaging a session counts as sending a message: Orbit asks first, summing up a long message aloud (the exact
  text is on screen).
- Summarize in 1-2 spoken sentences: how many are running, which need attention.
