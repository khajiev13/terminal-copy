"""Exercise the published commands and paste into a native desktop text control."""
import os
import platform
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path


def run(argv, **kwargs):
    return subprocess.run(argv, check=True, capture_output=True, timeout=60, **kwargs)


def paste():
    if sys.platform == "win32":
        script = """
Add-Type -AssemblyName System.Windows.Forms
$box = New-Object System.Windows.Forms.TextBox
$box.Multiline = $true
$box.Paste()
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::Write($box.Text)
"""
        return run(["powershell", "-NoProfile", "-STA", "-Command", script]).stdout
    if sys.platform == "darwin":
        script = """
import AppKit
_ = NSApplication.shared
let editor = NSTextView(frame: .zero)
editor.pasteAsPlainText(nil)
FileHandle.standardOutput.write(Data(editor.string.utf8))
"""
        return run(["swift", "-e", script]).stdout
    # GTK's asynchronous paste completes when the graphical main loop runs.
    script = """
import sys
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk
window = Gtk.Window()
view = Gtk.TextView()
window.add(view)
window.show_all()
buffer = view.get_buffer()
clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
completed = False
def finish(*_):
    global completed
    completed = True
    start, end = buffer.get_bounds()
    sys.stdout.buffer.write(buffer.get_text(start, end, True).encode())
    Gtk.main_quit()
buffer.connect("paste-done", finish)
def finish_empty(_clipboard, selection, *_):
    # GTK/X11 treats a zero-byte UTF8_STRING paste as a no-op and omits
    # paste-done. Confirm the actual selection length before accepting it.
    if not completed and selection.get_length() == 0:
        finish()
def begin_paste():
    # Wayland delivers the selection offer after the editor's surface is mapped.
    if not clipboard.wait_is_text_available():
        return True
    buffer.paste_clipboard(clipboard, None, True)
    clipboard.request_contents(Gdk.Atom.intern("UTF8_STRING", False), finish_empty)
    return False
GLib.timeout_add(25, begin_paste)
GLib.timeout_add_seconds(8, Gtk.main_quit)
Gtk.main()
if not completed:
    sys.exit("GTK did not complete a clipboard paste.")
"""
    return run(["/usr/bin/python3", "-c", script]).stdout


def main():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        account = "release-check-" + secrets.token_hex(5)
        publisher = dict(os.environ, TERMINAL_COPY_CONFIG_DIR=str(root / "publisher"))
        student = dict(os.environ, TERMINAL_COPY_CONFIG_DIR=str(root / "student"))
        folder = root / "another folder"
        folder.mkdir()
        sample = root / "selection sample.c"
        command = ["pulltext", account + "/selection_sort"]

        def check(expected):
            run(command, cwd=folder, env=student)
            result = paste()
            # Editors expose text using the native platform's newline convention.
            assert result.replace(b"\r\n", b"\n") == expected.replace(b"\r\n", b"\n"), (
                platform.platform(), repr(result), repr(expected))

        def check_stats(expected):
            result = run(["pushtext", "--stats", "selection_sort"], cwd=folder, env=publisher)
            unit = "pull" if expected == 1 else "pulls"
            assert result.stdout.decode().strip() == f"{account}/selection_sort: {expected} {unit}"

        source = "\t// café λ\nint answer = 42;\r\n\n".encode()
        sample.write_bytes(source)
        first = run(["pushtext", "selection_sort", sample.name], cwd=root, env=publisher,
                    input=("classroom-demo\n" + account + "\n").encode())
        assert ("pulltext " + account + "/selection_sort").encode() in first.stdout
        check_stats(0)
        check(source)
        check_stats(1)
        if os.environ.get("TC_VERIFY_REINSTALL") == "pipx":
            subprocess.run([sys.executable, "-m", "pipx", "reinstall", "terminal-copy"],
                           check=True, timeout=160)
        missing = subprocess.run(["pulltext", account + "/missing"], env=student, capture_output=True)
        assert missing.returncode != 0 and paste().replace(b"\r\n", b"\n") == source.replace(b"\r\n", b"\n")
        for updated in (b"// no final newline", b""):
            sample.write_bytes(updated)
            run(["pushtext", "selection_sort", str(sample)], cwd=folder, env=publisher, input=b"")
            check(updated)
        check_stats(3)
        print(f"Verified publishing, private pull totals, native paste, updates and failed pull on {platform.system()}.")


if __name__ == "__main__":
    main()
