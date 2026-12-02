import os
import shutil
import subprocess
import sys

from .windows import powershell


def windows_text_bytes(text):
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    return normalized.encode("utf-16-le")


_WINDOWS_COPY = """
Add-Type -AssemblyName System.Windows.Forms
$bytes = New-Object IO.MemoryStream
[Console]::OpenStandardInput().CopyTo($bytes)
$text = [Text.Encoding]::Unicode.GetString($bytes.ToArray())
$item = New-Object Windows.Forms.DataObject
$item.SetData([Windows.Forms.DataFormats]::UnicodeText, $false, $text)
[Windows.Forms.Clipboard]::SetDataObject($item, $true, 10, 100)
"""

_MAC_PLAIN_COPY = """
ObjC.import('AppKit');
var data = $.NSFileHandle.fileHandleWithStandardInput.readDataToEndOfFile;
var board = $.NSPasteboard.generalPasteboard;
board.clearContents;
if (!board.setDataForType(data, $.NSPasteboardTypeString)) throw Error('Clipboard unavailable');
"""


def copy_text(text):
    """Leave text available for the next paste after this process exits."""
    if sys.platform == "win32":
        try:
            powershell(_WINDOWS_COPY, data=windows_text_bytes(text))
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("Could not write to the Windows clipboard. Try again from your desktop.") from exc
        return

    env = None
    if sys.platform == "darwin":
        args = ["/usr/bin/pbcopy"]
        # pbcopy sniffs rich-text and PostScript headers. Keep source headers and BOMs literal.
        if text.startswith(("{\\rtf", "%!PS", "\ufeff")):
            args = ["/usr/bin/osascript", "-l", "JavaScript", "-e", _MAC_PLAIN_COPY]
        env = dict(os.environ, LC_ALL="en_US.UTF-8")
    elif sys.platform.startswith("linux"):
        if os.environ.get("WAYLAND_DISPLAY") or os.environ.get("WAYLAND_SOCKET"):
            args = ["wl-copy", "--type", "text/plain;charset=utf-8"]
            package = "wl-clipboard"
        elif os.environ.get("DISPLAY"):
            args = ["xclip", "-selection", "clipboard", "-in", "-target", "UTF8_STRING"]
            package = "xclip"
        else:
            raise ValueError("Open a terminal in a Wayland or X11 desktop session to use the clipboard.")
        if not shutil.which(args[0]):
            raise ValueError(f"Install the {package} package to copy text in this desktop session.")
    else:
        raise ValueError("Clipboard support requires Windows, macOS, or a Linux desktop.")

    try:
        # Linux helpers may fork a clipboard owner. It must not keep the CLI's pipes open.
        subprocess.run(args, input=text.encode("utf-8"), env=env, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=15, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"Could not copy text using {args[0]}. Check your desktop clipboard.") from exc
