#!/usr/bin/python3
"""redact-screenshot v0.4.1 (2026-12-25)

Black out private parts of a GNOME screenshot before you share it.

What it does
    Print Screen (after "key") or the app icon (after "install") opens a
    screenshot in Swappy with the rectangle tool, solid fill and black already
    chosen. Draw boxes, press Ctrl+S or Ctrl+C, and it
      1. checks that something was covered, that it is solid black, and that
         every mark is a filled box rather than an outline or a thin line,
      2. saves redacted-DATE-TIME.png next to your screenshots,
      3. puts the redacted picture on the clipboard, replacing the original
         that GNOME left there,
      4. opens the redacted file so you can look at it before sending.
    The original screenshot is only ever read, never changed.

What changed and why
    v0.4.1  Outlines and thin lines are refused. v0.4.0 only checked that
            everything drawn was black, so an empty black outline (Swappy's
            "f" key turns fill off) or a black line through the text passed
            as redacted while the text could still be read. Now each mark
            must be at least 8 x 8 pixels of solid black, and nothing that is
            not black may be enclosed by a mark. A picture that fails is saved
            as check-failed-, as before.
            Fewer pop-ups. Only warnings that matter are shown: a failed
            check, a picture that could not be copied, and errors that
            stopped the work. "Nothing was blacked out" and "already open"
            now only print to the terminal.
            A failed check now also says the original may still be on the
            clipboard.
    v0.4.0  No more routine pop-ups. This program no longer announces a normal
            save, and GNOME's pop-ups ("Screenshot captured", "... is ready")
            are held back for the few seconds in which they would appear.
            Warnings about an unsafe or failed redaction are still shown.
    v0.3.0  Made ready for other people's computers.
            Finds GNOME's screenshot folder in any language.
            Temporary files go in the per-user runtime folder.
            Ctrl+C in Swappy now gets the same checks as Ctrl+S.
            A picture that fails the checks never gets a redacted- name.
            unkey puts back the screenshot keys you had before.
            key refuses if another custom shortcut already uses Print Screen.
    v0.2.0  Added capture, key and unkey: one press takes the screenshot and
            opens it for redaction.
    v0.1.0  First version: the app icon, with black preselected. Swappy always
            starts in red and has no setting for that, so this gives Swappy an
            adjusted copy of its own window layout for that one run. The
            installed Swappy and your Swappy settings are not changed.

How to run it (dry run unless you add --apply)
    install [--apply]     add the icon and pin it to the dock
    uninstall [--apply]   remove the icon and unpin it
    open [--apply]        redact the newest screenshot (what the icon runs)
    capture [--apply]     take a screenshot, then redact it
    key [--apply]         make Print Screen run capture; GNOME's ordinary
                          screenshot tool moves to Ctrl+Print Screen
    unkey [--apply]       undo key
"""

import argparse
import fcntl
import gettext
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

HOME = Path.home()
VERSION = "0.4.1"
APP_ID = "redact-screenshot.desktop"
LAUNCHER = (Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local" / "share")
            / "applications" / APP_ID)
OLD_KEYS = (Path(os.environ.get("XDG_STATE_HOME") or HOME / ".local" / "state")
            / "redact-screenshot" / "previous-keys.json")
QUIET_MARK = OLD_KEYS.with_name("pop-ups-held-back")
REDACTED = "redacted-"
FAILED = "check-failed-"
TITLE = "Redact Screenshot"
GLADE = "/me/jtheoof/swappy/swappy.glade"
PNG_END = b"IEND\xaeB`\x82"
MEDIA_KEYS = "org.gnome.settings-daemon.plugins.media-keys"
SHELL_KEYS = "org.gnome.shell.keybindings"
KEY_PATH = ("/org/gnome/settings-daemon/plugins/media-keys/"
            "custom-keybindings/redact-screenshot/")
PACKAGES = "swappy wl-clipboard python3-gi gir1.2-gdkpixbuf-2.0 libglib2.0-bin"


class Problem(Exception):
    """Something to tell the user in plain words, as a pop-up."""


class Notice(Problem):
    """Something routine: printed in the terminal, never a pop-up."""


# ---------- talking to the desktop ----------

def notify(text, urgent=False):
    print(text)
    try:
        from gi.repository import Gio, GLib
        hints = {"urgency": GLib.Variant("y", 2 if urgent else 1)}
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync(
            "org.freedesktop.Notifications", "/org/freedesktop/Notifications",
            "org.freedesktop.Notifications", "Notify",
            GLib.Variant("(susssasa{sv}i)", (
                TITLE, 0, "swappy", TITLE, text, [], hints, -1)),
            None, Gio.DBusCallFlags.NONE, 3000, None)
    except Exception as err:  # a missing notification must not stop the work
        print(f"(could not show a notification: {err})", file=sys.stderr)


class Quiet:
    """Hold back GNOME's pop-ups for a moment, as Do Not Disturb does.

    Anything held back still goes to the notification list as usual. Urgent
    warnings, including this program's own, are shown regardless. If Do Not
    Disturb was already on, nothing is changed.
    """

    def __init__(self):
        from gi.repository import Gio
        name = "org.gnome.desktop.notifications"
        source = Gio.SettingsSchemaSource.get_default()
        found = source and source.lookup(name, True)
        self.settings = Gio.Settings.new(name) if found else None
        if QUIET_MARK.exists():  # an earlier run was cut short
            self.off(force=True)
        self.active = False

    def on(self):
        from gi.repository import Gio
        if (self.settings and not self.active
                and self.settings.get_boolean("show-banners")):
            QUIET_MARK.parent.mkdir(parents=True, exist_ok=True)
            QUIET_MARK.touch()
            self.settings.set_boolean("show-banners", False)
            Gio.Settings.sync()
            self.active = True

    def off(self, force=False):
        from gi.repository import Gio
        if self.settings and (force or self.active):
            self.settings.set_boolean("show-banners", True)
            Gio.Settings.sync()
            QUIET_MARK.unlink(missing_ok=True)
        self.active = False


def runtime_folder():
    """A private folder for temporary files, emptied when you log out."""
    folder = os.environ.get("XDG_RUNTIME_DIR")
    if not folder or not os.path.isdir(folder):
        raise Problem("There is no per-user runtime folder (XDG_RUNTIME_DIR). "
                      "Run this from inside your GNOME session.")
    return Path(folder)


def only_one():
    """Hold a lock so a second click cannot open a second copy."""
    lock = open(runtime_folder() / "redact-screenshot.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise Notice("A screenshot is already open for redacting. Finish or "
                     "close that one first.")
    return lock


def take_screenshot(quiet):
    """Open GNOME's area picker. Returns the saved file, or None if closed."""
    from gi.repository import Gio, GLib
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    token = f"redact{os.getpid()}"
    sender = bus.get_unique_name()[1:].replace(".", "_")
    request = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"
    loop = GLib.MainLoop()
    answer = {}

    def answered(_bus, _sender, _path, _interface, _signal, values):
        answer["code"], answer["results"] = values.unpack()
        loop.quit()

    bus.signal_subscribe("org.freedesktop.portal.Desktop",
                         "org.freedesktop.portal.Request", "Response",
                         request, None, Gio.DBusSignalFlags.NONE, answered)
    try:
        bus.call_sync(
            "org.freedesktop.portal.Desktop",
            "/org/freedesktop/portal/desktop",
            "org.freedesktop.portal.Screenshot", "Screenshot",
            GLib.Variant("(sa{sv})", ("", {
                "handle_token": GLib.Variant("s", token),
                "interactive": GLib.Variant("b", True)})),
            None, Gio.DBusCallFlags.NONE, 30000, None)
    except GLib.Error as err:
        raise Problem("GNOME's screenshot picker could not be opened "
                      f"({err.message}). Use Shift+Print Screen, then click "
                      "the Redact Screenshot icon.")
    # Wait until the picker has frozen the screen, so that the Do Not Disturb
    # sign in the top bar does not end up in the screenshot.
    GLib.timeout_add(700, quiet.on)
    GLib.timeout_add_seconds(600, loop.quit)  # do not wait for ever
    loop.run()
    uri = answer.get("results", {}).get("uri")
    if answer.get("code") != 0 or not uri:
        return None
    path = Gio.File.new_for_uri(uri).get_path()
    return Path(path) if path else None


# ---------- finding the screenshot ----------

def shots_folder():
    """Where GNOME saves screenshots, worked out the way GNOME does it."""
    from gi.repository import GLib
    pictures = GLib.get_user_special_dir(
        GLib.UserDirectory.DIRECTORY_PICTURES) or str(HOME)
    local = gettext.translation("gnome-shell", "/usr/share/locale",
                                fallback=True).gettext("Screenshots")
    for name in (local, "Screenshots"):
        if (Path(pictures) / name).is_dir():
            return Path(pictures) / name
    return Path(pictures) / local


def screenshots():
    """Screenshots in the folder, without the files this program made."""
    folder = shots_folder()
    if not folder.is_dir():
        return []
    return [p for p in folder.iterdir()
            if p.name.lower().endswith(".png") and p.is_file()
            and not p.name.lower().startswith((".", REDACTED, FAILED))]


def newest_screenshot():
    found = screenshots()
    if not found:
        raise Problem(f"No screenshot found in {shots_folder()}. "
                      "Take one with Print Screen first.")
    return max(found, key=lambda p: p.stat().st_mtime)


def wait_until_written(path):
    """If the icon is clicked very fast, GNOME may still be writing the file."""
    for _ in range(30):
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - 64))
            if PNG_END in handle.read():
                return
        time.sleep(0.1)
    raise Problem("The newest screenshot looks incomplete. Take it again.")


# ---------- preparing Swappy ----------

def swappy_layout():
    """Swappy's own window layout, set to start in black and simplified."""
    swappy = shutil.which("swappy")
    if not swappy:
        raise Problem("Swappy is not installed.")
    if not shutil.which("gresource"):
        raise Problem("The gresource tool is missing (libglib2.0-bin).")
    raw = subprocess.run(["gresource", "extract", swappy, GLADE],
                         capture_output=True).stdout
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise Problem("Could not read Swappy's window layout.")
    parts = {o.get("id"): o for o in root.iter("object") if o.get("id")}

    def setting(part, name, value):
        for prop in parts[part].findall("property"):
            if prop.get("name") == name:
                prop.text = value
                return
        prop = ET.Element("property", {"name": name})
        prop.text = value
        parts[part].insert(0, prop)

    try:
        setting("custom-color-button", "rgba", "rgb(0,0,0)")
        # Choosing the rectangle tool, which Swappy does at start, now also
        # chooses the custom colour, black.
        signal = ET.Element("signal", {
            "name": "toggled", "handler": "color_custom_clicked_handler",
            "swapped": "no"})
        rectangle = parts["rectangle"]
        last = max(i for i, child in enumerate(rectangle)
                   if child.tag == "signal")
        rectangle.insert(last + 1, signal)
        setting("color-custom-button", "active", "True")
        setting("btn-toggle-panel", "visible", "False")
        setting("copy", "visible", "False")  # Save copies too, after checks
        setting("save", "label", "Save")
        setting("save", "tooltip_text", "Save, copy and check (Ctrl+S)")
    except (KeyError, ValueError):
        raise Problem("This Swappy version has a different window layout, "
                      "so black could not be preset.")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def quoted(path):
    """Quote a folder for Swappy, which expands it like a shell would."""
    text = str(path)
    for char in '\\"$`':
        text = text.replace(char, "\\" + char)
    return '"' + text.replace("\\", "\\\\") + '"'


def swappy_environment(work):
    """Settings for this one run. Everything else in ~/.config still applies."""
    (work / "layout.glade").write_bytes(swappy_layout())
    config = work / "config"
    config.mkdir()
    real = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config")
    if real.is_dir():
        for item in real.iterdir():
            if item.name != "swappy":
                (config / item.name).symlink_to(item)
    (config / "swappy").mkdir()
    (config / "swappy" / "config").write_text(
        "[Default]\n"
        f"save_dir={quoted(work)}\n"
        "save_filename_format=result.png\n"
        "show_panel=false\n"
        "paint_mode=rectangle\n"
        "fill_shape=true\n"
        "early_exit=true\n"
        "custom_color=rgba(0,0,0,1)\n"   # used by newer Swappy versions
        "transparent=false\n"
        "auto_save=false\n")
    # Swappy's Ctrl+C hands the picture to a program called wl-copy. For this
    # run that is a stand-in which saves it, so that copying is checked too.
    tools = work / "tools"
    tools.mkdir()
    stand_in = tools / "wl-copy"
    stand_in.write_text('#!/bin/sh\nexec cat > "$REDACT_RESULT"\n')
    stand_in.chmod(0o700)
    if not os.access(stand_in, os.X_OK):
        raise Problem("Programs cannot run from the runtime folder, so Ctrl+C "
                      "could not be checked. Nothing was opened.")
    env = dict(os.environ)
    env["REDACT_RESULT"] = str(work / "result.png")
    env["PATH"] = f"{tools}:{env.get('PATH') or '/usr/bin:/bin'}"
    env["XDG_CONFIG_HOME"] = str(config)
    env["G_RESOURCE_OVERLAYS"] = f"{GLADE}={work / 'layout.glade'}"
    return env


# ---------- checking the result ----------

def rows(pixbuf):
    """Pixel bytes without the padding GdkPixbuf may add to each row."""
    data = pixbuf.read_pixel_bytes().get_data()
    width = pixbuf.get_width() * pixbuf.get_n_channels()
    stride = pixbuf.get_rowstride()
    if stride == width:
        return data[:width * pixbuf.get_height()]
    return b"".join(data[y * stride:y * stride + width]
                    for y in range(pixbuf.get_height()))


SOLID = 8         # each mark must hold SOLID x SOLID pixels of black
THIN_ALLOWED = 64  # black pixels outside such blocks that are let through
HOLE_ALLOWED = 8   # non-black pixels enclosed by marks that are let through


def solid_blocks(black, width, height):
    """Pixels that lie in some SOLID x SOLID square of black pixels.

    black has one byte per pixel, 255 or 0, read as one big number, so that
    shifting by 8 bits moves one pixel and by 8 * width bits moves one row.
    """
    if width < SOLID or height < SOLID:
        return 0
    row = 8 * width
    # Squares may only start where they fit inside the row.
    starts = int.from_bytes(
        (bytes([255]) * (width - SOLID + 1) + bytes(SOLID - 1)) * height,
        "little")
    corner = black
    step = 1
    while step < SOLID:  # SOLID black pixels to the right ...
        corner &= corner >> (8 * step)
        step *= 2
    corner &= starts
    step = 1
    while step < SOLID:  # ... in SOLID rows down
        corner &= corner >> (row * step)
        step *= 2
    grown = corner
    step = 1
    while step < SOLID:  # spread each found square back to its full size
        grown |= grown << (row * step)
        step *= 2
    step = 1
    while step < SOLID:
        grown |= grown << (8 * step)
        step *= 2
    return grown & ((1 << (8 * width * height)) - 1)


def enclosed(walls, not_black, width, height):
    """Count non-black pixels that marks shut in, as an empty outline does.

    Fills from the picture's edge through everything that is not a mark;
    whatever the fill cannot reach is inside a mark. Both arguments have one
    byte per pixel, 1 or 0. The fill works on runs along a row, so it is fast.
    """
    free = bytearray(walls.translate(bytes([1, 0]) + bytes(254)))
    stack = list(range(width))  # top row
    stack += range((height - 1) * width, height * width)  # bottom row
    stack += range(0, height * width, width)  # left edge
    stack += range(width - 1, height * width, width)  # right edge
    reached = 0
    while stack:
        i = stack.pop()
        if not free[i]:
            continue
        start = (i // width) * width
        end = start + width
        left = free.rfind(0, start, i) + 1 or start
        right = free.find(0, i, end)
        if right < 0:
            right = end
        free[left:right] = bytes(right - left)
        reached += not_black.count(1, left, right)
        for other in (start - width, start + width):
            if other < 0 or other >= width * height:
                continue
            j = free.find(1, other + left - start, other + right - start)
            while j >= 0:
                stack.append(j)
                k = free.find(0, j, other + right - start)
                if k < 0:
                    break
                j = free.find(1, k, other + right - start)
    return not_black.count(1) - reached


def check_result(original, result):
    """Return 'ok', 'nothing' (no boxes), 'not-solid', 'thin' or 'outline'."""
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
    before = GdkPixbuf.Pixbuf.new_from_file(str(original))
    after = GdkPixbuf.Pixbuf.new_from_file(str(result))
    size = (before.get_width(), before.get_height())
    if size != (after.get_width(), after.get_height()):
        return "not-solid"
    old, new = rows(before), rows(after)
    old_step, new_step = before.get_n_channels(), after.get_n_channels()
    count = size[0] * size[1]

    # One byte per pixel, 255 or 0: did it change, and is it now not black?
    any_bit = bytes([0]) + bytes([255]) * 255
    changed = not_black = 0
    for channel in range(3):
        a = int.from_bytes(old[channel::old_step], "little")
        b_bytes = new[channel::new_step]
        b = int.from_bytes(b_bytes, "little")
        changed |= int.from_bytes(
            (a ^ b).to_bytes(count, "little").translate(any_bit), "little")
        not_black |= int.from_bytes(b_bytes.translate(any_bit), "little")
    if old_step == 4:
        # See-through pixels (window shadows) are flattened by Swappy: ignore.
        opaque = bytes(255) + bytes([255])
        changed &= int.from_bytes(old[3::4].translate(opaque), "little")
    if not changed:
        return "nothing"
    # A box edge can leave a one-pixel grey line. A 2x2 block that changed but
    # is not black means blur, another colour or a see-through box.
    bad = changed & not_black
    row = 8 * size[0]
    block = bad & (bad >> 8) & (bad >> row) & (bad >> (row + 8))
    if count - block.to_bytes(count, "little").count(0) > 8:
        return "not-solid"

    # Black is not enough: an empty outline or a line through the text is
    # black too. Each mark must be made of solid black squares ...
    every = (1 << (8 * count)) - 1
    black = every ^ not_black
    marks = changed & black
    thin = marks & ~solid_blocks(black, size[0], size[1])
    if count - thin.to_bytes(count, "little").count(0) > THIN_ALLOWED:
        return "thin"
    # ... and must not shut in anything that can still be read.
    ones = bytes([0]) + bytes([1]) * 255
    walls = marks.to_bytes(count, "little").translate(ones)
    readable = not_black.to_bytes(count, "little").translate(ones)
    if enclosed(walls, readable, size[0], size[1]) > HOLE_ALLOWED:
        return "outline"
    return "ok"


def copy_picture(path):
    if not shutil.which("wl-copy"):
        return False
    with open(path, "rb") as handle:
        try:
            done = subprocess.run(["wl-copy", "--type", "image/png"],
                                  stdin=handle, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, timeout=10)
        except subprocess.TimeoutExpired:
            return False
    return done.returncode == 0


# ---------- commands ----------

def cmd_open(apply):
    shot = newest_screenshot()
    if not apply:
        swappy_layout()
        print(f"Dry run. Would open: {shot.name}")
        print(f"Folder: {shot.parent}")
        print("Would save the copy as redacted-DATE-TIME.png")
        print("Black, rectangle and solid fill can be preset: yes")
        return
    lock = only_one()
    quiet = Quiet()
    try:
        redact(shot, lock, quiet)
    finally:
        quiet.off()


def cmd_capture(apply):
    if not apply:
        swappy_layout()
        print("Dry run. Would open GNOME's screenshot picker, then open the")
        print("screenshot you take in Swappy, ready to black out.")
        return
    lock = only_one()
    quiet = Quiet()
    try:
        earlier = set(screenshots())
        shot = take_screenshot(quiet)
        if shot is None:
            # GNOME can report "closed" while a big picture is being saved.
            for _ in range(20):
                time.sleep(0.1)
                new = [p for p in screenshots() if p not in earlier]
                if new:
                    shot = new[0]
                    break
        if shot is None:
            print("No screenshot was taken.")
            return
        redact(shot, lock, quiet)
    finally:
        quiet.off()


def keep(picture, folder, prefix):
    """Move a finished picture into the folder without replacing any file."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for extra in [""] + [f"-{n}" for n in range(2, 100)]:
        target = folder / f"{prefix}{stamp}{extra}.png"
        try:
            with open(target, "xb") as out, open(picture, "rb") as source:
                shutil.copyfileobj(source, out)
            return target
        except FileExistsError:
            continue
    raise Problem("The redacted picture could not be saved.")


def redact(shot, lock, quiet):
    """Open one screenshot in Swappy, then check, copy and show the result."""
    wait_until_written(shot)
    work = Path(tempfile.mkdtemp(prefix="redact-screenshot-",
                                 dir=runtime_folder()))
    try:
        environment = swappy_environment(work)
        quiet.on()
        swappy = subprocess.Popen(["swappy", "-f", str(shot)],
                                  env=environment)
        try:
            swappy.wait(timeout=3)  # long enough for "... is ready"
        except subprocess.TimeoutExpired:
            quiet.off()
            swappy.wait()
        draft = work / "result.png"
        if not draft.exists():
            if swappy.returncode:
                raise Problem("Swappy stopped with an error. Nothing was "
                              "saved.")
            print("Closed without saving.")
            return
        verdict = check_result(shot, draft)
        if verdict == "nothing":
            raise Notice("Nothing was blacked out, so nothing was saved. "
                         "The clipboard may still hold the original.")
        # Only a picture that passed the checks gets a redacted- name.
        passed = verdict == "ok"
        result = keep(draft, shot.parent, REDACTED if passed else FAILED)
    finally:
        shutil.rmtree(work, ignore_errors=True)  # links are not followed

    if not passed:
        subprocess.Popen(["xdg-open", str(result)])
        reason = {
            "not-solid": "something other than solid black was used",
            "thin": "a line or a very small box was used. Cover text with "
                    "filled boxes at least 8 pixels high",
            "outline": "a box is only an outline, so what is inside can "
                       "still be read. Press f in Swappy to fill boxes again",
        }[verdict]
        raise Problem(f"Careful: {reason}. The picture was saved as "
                      f"{result.name} and not copied, and the clipboard may "
                      "still hold the ORIGINAL. Do not send it as a redacted "
                      "picture.")
    quiet.on()
    copied = copy_picture(result)
    lock.close()
    subprocess.Popen(["xdg-open", str(result)])
    if copied:
        print(f"Saved {result.name} and copied it. "
              "Check it, then paste or attach it.")
    else:
        notify(f"Saved {result.name}, but it could not be copied. The "
               "clipboard may still hold the ORIGINAL, so attach the file "
               "instead of pasting.", urgent=True)
    time.sleep(3)  # the picture viewer may also announce that it is ready


def launcher_text():
    script = str(Path(__file__).resolve())
    for char in '\\"`$':
        script = script.replace(char, "\\" + char)
    script = script.replace("%", "%%")
    return ("[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={TITLE}\n"
            "Comment=Black out private parts of the newest screenshot\n"
            f'Exec=/usr/bin/python3 "{script}" open --apply\n'
            "Icon=swappy\n"
            "Terminal=false\n"
            "StartupNotify=false\n"
            "Categories=Utility;Graphics;\n"
            "Keywords=screenshot;redact;black;swappy;\n")


def dock(add, apply):
    """Pin or unpin the icon. Returns a line describing it."""
    from gi.repository import Gio
    source = Gio.SettingsSchemaSource.get_default()
    if not source or not source.lookup("org.gnome.shell", True):
        return "Dock: GNOME's dock setting was not found, skipped"
    shell = Gio.Settings.new("org.gnome.shell")
    pinned = shell.get_strv("favorite-apps")
    wanted = [a for a in pinned if a != APP_ID] + ([APP_ID] if add else [])
    if (APP_ID in pinned) == add:
        return "Dock: no change needed"
    if apply:
        shell.set_strv("favorite-apps", wanted)
        Gio.Settings.sync()
    return "Dock: " + ("pin the icon" if add else "unpin the icon")


def settings(schema, path=None):
    from gi.repository import Gio
    source = Gio.SettingsSchemaSource.get_default()
    if not source or not source.lookup(schema, True):
        raise Problem(f"This GNOME version has no {schema} setting, so the "
                      "key cannot be changed from here.")
    if path:
        return Gio.Settings.new_with_path(schema, path)
    return Gio.Settings.new(schema)


def cmd_key(apply):
    from gi.repository import Gio, GLib
    shell, media = settings(SHELL_KEYS), settings(MEDIA_KEYS)
    ours = settings(MEDIA_KEYS + ".custom-keybinding", KEY_PATH)
    swappy_layout()
    picker = [k for k in shell.get_strv("show-screenshot-ui") if k != "Print"]
    if "<Control>Print" not in picker:
        picker.append("<Control>Print")
    paths = media.get_strv("custom-keybindings")
    for path in paths:
        other = settings(MEDIA_KEYS + ".custom-keybinding", path)
        if path != KEY_PATH and other.get_string("binding") == "Print":
            raise Problem("Your custom shortcut "
                          f"\"{other.get_string('name')}\" already uses "
                          "Print Screen. Change that one first.")
    print("Print Screen:       take a screenshot, then redact it")
    print("Ctrl+Print Screen:  GNOME's ordinary screenshot tool")
    if apply:
        script = GLib.shell_quote(str(Path(__file__).resolve()))
        if KEY_PATH not in paths:  # remember what to put back
            before = shell.get_user_value("show-screenshot-ui")
            OLD_KEYS.parent.mkdir(parents=True, exist_ok=True)
            OLD_KEYS.write_text(json.dumps(
                None if before is None else before.unpack()))
        shell.set_strv("show-screenshot-ui", picker)
        ours.set_string("name", TITLE)
        ours.set_string("command",
                        f"/usr/bin/python3 {script} capture --apply")
        ours.set_string("binding", "Print")
        if KEY_PATH not in paths:
            media.set_strv("custom-keybindings", paths + [KEY_PATH])
        Gio.Settings.sync()
    print("Mapped." if apply else "Dry run: nothing was changed.")


def cmd_unkey(apply):
    from gi.repository import Gio
    shell, media = settings(SHELL_KEYS), settings(MEDIA_KEYS)
    ours = settings(MEDIA_KEYS + ".custom-keybinding", KEY_PATH)
    if KEY_PATH not in media.get_strv("custom-keybindings"):
        print("Print Screen was not mapped by this program. Nothing to undo.")
        return
    try:
        before = json.loads(OLD_KEYS.read_text())
    except (OSError, ValueError):
        before = None  # mapped by v0.2.0, which kept no record
    keys = shell.get_default_value("show-screenshot-ui").unpack()
    print("GNOME's screenshot tool goes back to: "
          + (", ".join(keys if before is None else before) or "no key"))
    if apply:
        media.set_strv("custom-keybindings",
                       [p for p in media.get_strv("custom-keybindings")
                        if p != KEY_PATH])
        for name in ("name", "command", "binding"):
            ours.reset(name)
        if before is None:
            shell.reset("show-screenshot-ui")
        else:
            shell.set_strv("show-screenshot-ui", before)
        OLD_KEYS.unlink(missing_ok=True)
        Gio.Settings.sync()
    print("Undone." if apply else "Dry run: nothing was changed.")


def missing_parts():
    missing = [t for t in ("swappy", "wl-copy", "gresource", "xdg-open")
               if not shutil.which(t)]
    try:
        import gi
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf  # noqa: F401
    except (ImportError, ValueError):
        missing.append("python3-gi")
    return missing


def cmd_install(apply):
    missing = missing_parts()
    if missing:
        raise Problem(f"Missing: {', '.join(missing)}. Install with:\n"
                      f"  sudo apt install {PACKAGES}")
    swappy_layout()
    print("Swappy: black, rectangle and solid fill can be preset")
    print(f"Icon:   {LAUNCHER}")
    if apply:
        LAUNCHER.parent.mkdir(parents=True, exist_ok=True)
        LAUNCHER.write_text(launcher_text())
    print(dock(True, apply))
    print("Installed." if apply else "Dry run: nothing was changed.")


def cmd_uninstall(apply):
    print(dock(False, apply))
    print(f"Remove: {LAUNCHER}")
    if apply:
        LAUNCHER.unlink(missing_ok=True)
    print("Removed." if apply else "Dry run: nothing was changed.")


def main():
    parser = argparse.ArgumentParser(
        description="Black out private parts of the newest screenshot.")
    parser.add_argument("command", choices=[
        "install", "uninstall", "open", "capture", "key", "unkey"])
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--apply", action="store_true",
                        help="really do it (without this, only show the plan)")
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))  # tidy up first
    try:
        {"install": cmd_install, "uninstall": cmd_uninstall,
         "open": cmd_open, "capture": cmd_capture,
         "key": cmd_key, "unkey": cmd_unkey}[args.command](args.apply)
    except Problem as problem:
        if (args.command in ("open", "capture") and args.apply
                and not isinstance(problem, Notice)):
            notify(str(problem), urgent=True)
        else:
            print(problem)
        sys.exit(1)
    except Exception as err:
        if args.command in ("open", "capture") and args.apply:
            notify(f"Unexpected error: {err}. Do not send anything until "
                   "you have checked it.", urgent=True)
        raise


if __name__ == "__main__":
    main()
