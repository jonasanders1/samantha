# Third-party notices

## Freefall

Parts of Samantha are adapted from Freefall (https://github.com/walidboulanouar/freefall):

- `samantha/instant.py`: the grammar and strictness rules of the instant commands in the app in front
  (scroll, again / a little more, tabs, zoom, press, type, open), from `src/freefall/instant.py`.
- `samantha/pill.py`: the confirmation pill at the target, after the ConfirmPill in
  `app/Sources/FreefallClient/UI/BuddyViews.swift` (without its countdown).
- `samantha/acting.py`: one worker at a time on the mouse and keyboard (a file lock), after
  `src/freefall/safety/acting.py` (with a short wait instead of refusing at once).
- `samantha/guide.py` and `samantha/guide_overlay.py`: Guide mode's drawing grammar (a subset) and placement,
  after `src/freefall/draw.py`, `app/Sources/FreefallCore/DrawGeometry.swift` and
  `app/Sources/FreefallClient/UI/DrawLayer.swift`.
- `samantha/companion.py`: the companion's flight, trail and states, after
  `app/Sources/FreefallClient/UI/Flight.swift` and `BuddyModel.swift`.

```
MIT License

Copyright (c) 2026 Freefall contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
