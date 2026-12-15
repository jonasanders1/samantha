---
name: send-message
description: Use whenever the user asks to send, post, reply, forward or schedule a message (Slack, email, a Claude Code or Paradev session, anything another person or agent reads).
---

# Sending a message

1. Work out the exact recipient (person, channel or session). Look it up if needed (e.g. Slack user search);
   if two people match, ask which one.
2. Write the exact final text. Keep the user's wording; fix only obvious speech-recognition mistakes.
   End it with the tag line "Sent by Samantha (<user>'s assistant)" with the user's first name (your instructions give it exactly): on its own line after a blank line in emails
   (above any signature), on a new line in chats. Leave it off only when the user says "no tag" for this message.
3. Call the send tool directly with that recipient and text. Samantha reads back "Send on Slack to Ola, word for
   word: ... Should I send it?" and only lets it through after a spoken yes. Do not ask for confirmation
   yourself as well.
4. If the user wants changes, call the tool again with the new text: it's read back again.
5. If denied: say it wasn't sent. Never try another route.
6. For drafts the user wants to look at first, use a draft tool (e.g. slack_send_message_draft) - also read back.
