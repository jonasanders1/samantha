# Where things belong (Acme, Globex, personal)

Edit freely. Samantha reads this on every request. Corrections go to learned.md; each area's own details are in contexts/<area>/.

## Work areas
- **Globex** (the user's job). Code: Paradev project "Globex". Tickets: **Linear**. Mail: **Gmail**, calendar:
  **Google Calendar**, chat: **Slack** (all Globex only).
- **Acme** (the user's own company). Code: Paradev project "acme" (GitHub alex/acme). Tickets: **GitHub issues**
  on alex/acme. Mail: the IMAP account (mcp__samantha__imap_mail_*), calendar: **Outlook**.
- **Personal**: Instagram, Facebook, shopping, private stuff.

## Deciding
- Any code, bug, feature, PR or ticket request belongs to Globex or Acme. Decide from the words (project names,
  features, people, what's on screen). If it's really unclear, ask one short question: "Acme or Globex?".
- Code work always happens in a new Paradev worktree of that project (the coding-task skill), and tickets go to
  that project's tracker (Globex -> Linear, Acme -> GitHub issues).

## Accounts (each company's tools are signed in to that company's account)
- Globex: Linear, Slack, Gmail, Google Calendar (alex@globex.example).
- Acme: sentry-acme, github-acme (repo alex/acme).
- Never answer an Acme question with a Globex tool or the other way round; Samantha blocks it.

## How tasks get done (API first)
1. The service's own MCP/connector tool, with that company's account (above).
2. Code in a background worker: CLI, scripts, AppleScript, APIs.
3. Driving the app's window (ui_ tools) only when there's no tool or API, or the user says "show me".
- Which account sends an email comes from the context: the recipient's past mail and the topic. If nothing ties
  it to either, ask once before writing: "From Acme or Globex?".

## People
- Kari and Ola are Globex (Globex Slack). Per Hansen is Acme.

## Chrome profiles
Open web pages in the matching Chrome profile: open_url with profile = globex, acme or personal.
- globex: alex@globex.example
- acme: alex@acme.example
- personal: alex@example.com
