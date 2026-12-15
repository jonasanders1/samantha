---
name: draw-signature
description: Use when the user asks to draw a signature (or a better signature) in Preview, or to draw anything with the mouse/trackpad in an app (ui_draw).
---

# Drawing a signature in Preview

ui_draw needs the real mouse: Preview comes to the front while you draw. Tell the user in a few words that
you're taking the mouse for a moment (their touch pauses you; Esc twice stops you).

Tested on this Mac (Dec 2026): Preview's own signature pad (Tools > Annotate > Signature > Manage Signatures >
Create Signature > Trackpad) does NOT take ui_draw strokes: it only reads real fingers after "Click Here to
Begin" (which hides the cursor and grabs the trackpad until a key is pressed). Don't draw there and never press
"Click Here to Begin". Preview's Markup Draw tool does take ui_draw strokes, smoothly.

## Drawing it on a document (Markup Draw)
1. Only on the document the user named, and only when they asked for it to be signed. `ui_open("Preview",
   window="<document name>")`.
2. Turn on Markup Draw: `ui_do(app="Preview", steps=[{"do": "click", "label": "Draw"}])` (the toolbar
   checkbox "Draw"; show the Markup toolbar first with View > Show Markup Toolbar if it isn't there).
3. Find where the signature goes: `mcp__samantha__screenshot`, Read it (pixels are screen points), and pick a
   rect [x, y, width, height] over the signature line, about 4:1 wide.
4. Draw the name in cursive: `ui_draw(app="Preview", rect=[...], strokes=[...])`:
   - points are fractions of the rect (0,0 top left); baseline ~0.7, x-height ~0.45, tall letters to ~0.1,
     descenders to ~0.85; left to right from ~0.05.
   - one stroke per connected run of letters, lifting only where a hand would (capital, i-dots, t-crosses,
     underline). 4-8 points per letter; the tool draws a smooth curve through them.
   - example, a five-letter first name + underline: capital [[0.06,0.12],[0.1,0.1],[0.11,0.3],[0.11,0.55],[0.09,0.75],[0.05,0.82],
     [0.02,0.74]]; the rest [[0.14,0.58],[0.18,0.46],[0.23,0.5],[0.22,0.67],[0.16,0.7],[0.15,0.58],[0.2,0.5],
     [0.27,0.5],[0.29,0.7],[0.31,0.52],[0.35,0.47],[0.38,0.56],[0.38,0.7],[0.41,0.62],[0.46,0.5],[0.42,0.48],
     [0.39,0.6],[0.42,0.7],[0.47,0.55],[0.47,0.5],[0.47,0.66],[0.5,0.7],[0.55,0.5],[0.58,0.6],[0.56,0.7],
     [0.51,0.69],[0.6,0.64],[0.66,0.55]]; underline [[0.04,0.9],[0.3,0.87],[0.62,0.84]].
5. Check: screenshot and Read it. If it's ugly, Edit > Undo (cmd+z) and draw again with adjusted points. At
   most three tries, then show the user and ask.
6. If ui_draw says another app is on top, the window moved: screenshot again for the new position.

## A saved signature (for Sign > signature list)
Preview only saves signatures from the trackpad pad, the camera or an iPhone. Tell the user that part needs
their finger or a photo of their signature on paper; offer to open the dialog for them.

Never sign a contract or form on the user's behalf without them saying so for that document.
