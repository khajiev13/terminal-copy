import base64
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4


class ClipboardTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin", "uses the macOS pasteboard service")
    def test_plain_source_with_format_headers_on_a_disposable_mac_pasteboard(self):
        from terminal_copy.clipboard import copy_text
        # Redirect the AppKit write to a named board so normal tests preserve the user's clipboard.
        target = '$.NSPasteboard.pasteboardWithName("terminal-copy-test-' + uuid4().hex + '")'
        real_run = subprocess.run
        def write_named(args, **kwargs):
            self.assertNotEqual(args[0], "/usr/bin/pbcopy", "pbcopy infers a rich type from these headers")
            self.assertIn("$.NSPasteboard.generalPasteboard", args[-1])
            script = args[-1].replace("$.NSPasteboard.generalPasteboard", target)
            return real_run([*args[:-1], script], **kwargs)
        def native(script):
            return real_run(["/usr/bin/osascript", "-l", "JavaScript", "-e",
                             "ObjC.import('AppKit'); var board = " + target + "; " + script],
                            capture_output=True, check=True).stdout.strip()
        if native("board.isNil()") == b"true":
            self.skipTest("the desktop pasteboard service is unavailable in this session")
        try:
            for source in ("{\\rtf1 example}", "%!PS-Adobe-3.0 EPSF-3.0\nשלום", "\ufeffstart\r\n"):
                with patch.object(subprocess, "run", side_effect=write_named):
                    copy_text(source)
                encoded = native("ObjC.unwrap(board.dataForType($.NSPasteboardTypeString).base64EncodedStringWithOptions(0))")
                self.assertEqual(base64.b64decode(encoded), source.encode())
        finally:
            native("board.releaseGlobally;")

    def test_windows_encodes_unicode_with_crlf_and_all_trailing_newlines(self):
        from terminal_copy.clipboard import windows_text_bytes
        for source, expected in [("", ""), ("\ufeffé🙂", "\ufeffé🙂"), ("a\n\r\nb\r\r", "a\r\n\r\nb\r\n\r\n"),
                                 ("\tlast", "\tlast"), ("\n\n", "\r\n\r\n")]:
            self.assertEqual(windows_text_bytes(source), expected.encode("utf-16-le"))

    @unittest.skipUnless(os.name == "posix", "fixture uses a POSIX shell")
    def test_linux_selects_the_session_clipboard_and_passes_exact_bytes(self):
        from terminal_copy.clipboard import copy_text
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for helper in ("wl-copy", "xclip"):
                script = root / helper
                script.write_text('#!/bin/sh\nprintf "%s\\n" "$0" "$@" > "$OPTIONS"\n/bin/cat > "$COPIED"\n')
                script.chmod(0o700)
            for session, helper in [({"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}, "wl-copy"),
                                    ({"DISPLAY": ":0"}, "xclip")]:
                env = dict(PATH=directory, COPIED=str(root / "text"), OPTIONS=str(root / "options"), **session)
                with patch.dict(os.environ, env, clear=True), patch.object(sys, "platform", "linux"):
                    copy_text("  ☕\r\n\n")
                options = (root / "options").read_text().splitlines()
                self.assertEqual(Path(options[0]).name, helper)
                if helper == "xclip":
                    self.assertIn("clipboard", options)
                self.assertEqual((root / "text").read_bytes(), "  ☕\r\n\n".encode())

    def test_linux_names_missing_package_or_desktop_session(self):
        from terminal_copy.clipboard import copy_text
        for session, hint in [({"WAYLAND_DISPLAY": "wayland-0"}, "wl-clipboard"),
                              ({"DISPLAY": ":0"}, "xclip"), ({}, "desktop")]:
            with patch.dict(os.environ, dict(PATH="", **session), clear=True), patch.object(sys, "platform", "linux"):
                with self.assertRaisesRegex(ValueError, hint):
                    copy_text("text")

    @unittest.skipUnless(os.environ.get("TERMINAL_COPY_TEST_DESKTOP") == "1",
                         "requires a disposable desktop clipboard")
    def test_native_clipboard_survives_writer_exit(self):
        if os.name == "nt":
            read = ["powershell.exe", "-NoProfile", "-STA", "-NonInteractive", "-Command",
                    "Add-Type -AssemblyName System.Windows.Forms; "
                    "if (![Windows.Forms.Clipboard]::ContainsText([Windows.Forms.TextDataFormat]::UnicodeText)) "
                    "{exit 3}; $t = [Windows.Forms.Clipboard]::GetText(); "
                    "$b = [Text.Encoding]::UTF8.GetBytes($t); "
                    "[Console]::OpenStandardOutput().Write($b,0,$b.Length)"]
        elif sys.platform == "darwin":
            read = ["/usr/bin/pbpaste", "-Prefer", "txt"]
        elif os.environ.get("WAYLAND_DISPLAY"):
            read = ["wl-paste", "--no-newline"]
        else:
            read = ["xclip", "-selection", "clipboard", "-out", "-target", "UTF8_STRING"]
        for text in ("\tcafé ☕🙂\r\n2\n\n", "", "no newline"):
            subprocess.run([sys.executable, "-c", "import sys; from terminal_copy.clipboard import copy_text; "
                            "copy_text(sys.stdin.buffer.read().decode())"], input=text.encode(), check=True)
            expected = text.replace("\r\n", "\n").replace("\n", "\r\n") if os.name == "nt" else text
            result = subprocess.run(read, capture_output=True, check=True, timeout=10,
                                    env=dict(os.environ, LC_ALL="en_US.UTF-8"))
            self.assertEqual(result.stdout, expected.encode())
