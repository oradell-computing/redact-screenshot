# redact-screenshot

Black out private parts of a GNOME screenshot before you share it.

Press Print Screen, select an area, and the screenshot opens in
[Swappy](https://github.com/jtheoof/swappy) with the rectangle tool, solid fill
and black already chosen. Draw your boxes and press Ctrl+S or Ctrl+C. The redacted picture
is checked, saved, copied to the clipboard and opened for you to look at.

This is a small helper around Swappy. It is not part of the Swappy or GNOME
projects.

## What it checks

- **Was anything covered?** If not, nothing is saved.
- **Is it solid black?** Blur and other colours can often be seen through or
  reversed.
- **Is every mark a filled box?** An empty outline (Swappy's `f` key turns fill
  off) or a line through the text is black too, but leaves the text readable.
  Each mark must be at least 8 × 8 pixels of solid black, and nothing readable
  may be enclosed by a mark.

A picture that fails any check is saved as `check-failed-….png`, never as
`redacted-….png`, and is not copied. A pop-up says why.

## What it cannot do

- **It cannot know what is private.** Always look at the result before you send it.
- **It does not delete the original.** The unredacted screenshot stays in your
  screenshot folder.
- **The original is on the clipboard until you save.** GNOME copies every
  screenshot as you take it. If you close Swappy without saving, it stays there.
- **Box edges can be one pixel soft.** Draw boxes slightly larger than the text.
- **Very small boxes are refused.** A box under 8 pixels high counts as a line.
  Draw it larger.
- **An uncovered area completely surrounded by black boxes is refused**, because
  it looks the same as an empty outline. Crop the picture instead.
- **Some marks that leave text readable still pass.** Use filled boxes that cover
  all of the private text, and look at the saved picture. The checks can miss:
  - lines 8 pixels or thicker, and very short thin lines
  - thick black brush strokes, or separate boxes, with text showing in the gaps
  - a line across text on a pure black background
  - a thick outline that runs off the picture's edge or is drawn on pure black
- **Copies can survive elsewhere.** Clipboard-history extensions and the
  thumbnails in `~/.cache/thumbnails` can keep the original even after you
  delete it.

## Requirements

GNOME on Wayland, Python 3 and Swappy. On Debian:

```bash
sudo apt install swappy wl-clipboard python3-gi gir1.2-gdkpixbuf-2.0 libglib2.0-bin
```

| Version | Tested on |
|---|---|
| 0.4.1 | The new checks, on generated test pictures. Not yet on a real desktop |
| 0.4.0 | A real Debian GNOME desktop: icon, Print Screen key, capture and redaction |
| 0.4.0 | A simulated desktop with Swappy 1.5.1, 1.7.1 and 1.8.0 |

Other distributions have not been tested.

## Install

Put the script in a folder where it can stay, because the icon and the key point
to it. Every command only shows its plan until you add `--apply`.

```bash
python3 redact-screenshot_v0.4.1.py install            # show the plan
python3 redact-screenshot_v0.4.1.py install --apply    # add the icon to the dock
python3 redact-screenshot_v0.4.1.py key --apply        # optional: use Print Screen
```

After `key --apply`:

| Key | What it does |
|---|---|
| Print Screen | Take a screenshot, then redact it |
| Ctrl+Print Screen | GNOME's ordinary screenshot tool |
| Shift+Print Screen, Alt+Print Screen | Unchanged. Click the icon to redact the result |

## Use without the icon or key

```bash
python3 redact-screenshot_v0.4.1.py open --apply       # redact the newest screenshot
python3 redact-screenshot_v0.4.1.py capture --apply    # take one, then redact it
```

## Uninstall

```bash
python3 redact-screenshot_v0.4.1.py unkey --apply      # put your old keys back
python3 redact-screenshot_v0.4.1.py uninstall --apply  # remove the icon
```

Then delete the script.

## What it changes on your computer

- `install` adds `~/.local/share/applications/redact-screenshot.desktop` and pins
  it to the dock.
- `key` adds one custom shortcut, moves GNOME's picker to Ctrl+Print Screen, and
  keeps your old setting in `~/.local/state/redact-screenshot/` for `unkey`.
- While a screenshot opens and closes, it turns on Do Not Disturb for a few
  seconds to hold back GNOME's routine pop-ups, then turns it off again. Held-back
  messages still go to the notification list, and this tool's own warnings are
  still shown. If Do Not Disturb was already on, it stays on.
- Working files go in the per-user runtime folder and are removed after each run.
- Pop-ups appear only when something needs your attention: a failed check, a
  picture that could not be copied, or an error that stopped the work. Routine
  messages, such as "nothing was blacked out", only print in a terminal.

It needs no administrator rights and makes no network connections. Swappy and
your Swappy settings are not modified.

## How black is preselected

Swappy always starts in red and has no setting for that. For each run, the script
reads the window layout from your installed Swappy, adjusts a temporary copy and
asks Swappy to use it through GLib's `G_RESOURCE_OVERLAYS`. If a future Swappy
changes its layout, the script stops with a message.

## Licence

MIT. See [LICENSE](LICENSE). Swappy is also MIT licensed, © Jeremy Attali. None
of its code is included here.
