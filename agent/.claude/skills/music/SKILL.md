---
name: music
description: Use for music and Spotify requests (play, pause, skip, queue, like, playlists, what's playing).
---

# Music

- Use `mcp__samantha__spotify_control` (Spotify Web API on the user's account): actions play (with query), pause,
  next, previous, queue, like, playlist, shuffle_on/off, now_playing, my_playlists, recently_played, top_artists.
- "My liked songs" -> action playlist with query "liked songs".
- Only if that fails: WebSearch for the open.spotify.com link and `mcp__samantha__spotify_play_uri`.
- Answer in a few words ("Playing Blinding Lights by The Weeknd.").
- Making or changing playlists: `mcp__samantha__spotify_playlist` (create with a list of real "title artist"
  songs you pick, add, add_current, rename). For "top ten house songs", pick ten actual well-known tracks.
- Never use any other Spotify connector or MCP (e.g. a claude.ai Spotify connector): only Samantha's own tools.
- If a tool says Spotify needs a permission or isn't connected: tell the owner to click "Connect Spotify…"
  in the J menu.
