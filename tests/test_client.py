import concurrent.futures
import contextlib
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = "\tπ 🧑🏽‍💻\r\nnext\n\n".encode()


class TextService(BaseHTTPRequestHandler):
    def parse_request(self):
        if not super().parse_request():
            return False
        if self.headers.get("User-Agent", "").startswith("Python-urllib/"):
            self.send_error(403, "The public API requires an identified client")
            return False
        return True

    def log_message(self, *args):
        pass

    def do_PUT(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        name = self.path.split("/")[3]
        key = self.headers.get("Authorization")
        self.server.writes.append((self.path, key, body))
        if self.server.redirect:
            self.send_response(307)
            self.send_header("Location", self.server.redirect)
            self.end_headers()
            return
        if not key or not re.fullmatch(r"Bearer [A-Za-z0-9_-]{43}", key):
            self.send_error(401)
            return
        if self.server.owners.setdefault(name, key) != key:
            self.send_response(409)
            self.end_headers()
            self.wfile.write(b'{"error":"Username taken."}')
            return
        self.server.texts[self.path] = body
        if self.server.drop:
            self.server.drop = False
            self.connection.shutdown(socket.SHUT_RDWR)
            self.connection.close()
            return
        self.send_response(201)
        self.end_headers()

    def do_GET(self):
        self.server.reads.append((self.path, self.headers.get("Authorization")))
        if self.server.redirect:
            self.send_response(307)
            self.send_header("Location", self.server.redirect)
            self.end_headers()
            return
        found = self.path in self.server.texts
        self.send_response(200 if found else 404)
        if self.server.truncate and found:
            self.send_header("Content-Length", str(len(self.server.texts[self.path]) + 1))
        self.end_headers()
        self.wfile.write(self.server.texts[self.path] if found else b'{"error":"Snippet not found."}')


@contextlib.contextmanager
def service():
    with ThreadingHTTPServer(("127.0.0.1", 0), TextService) as server:
        server.owners = {"taken": "another key"}
        server.texts, server.writes, server.reads = {}, [], []
        server.drop, server.redirect, server.truncate = False, None, False
        server.url = f"http://127.0.0.1:{server.server_port}"
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01})
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.server = stack.enter_context(service())
        self.config = self.base / "profile"
        self.env = dict(os.environ, PYTHONPATH=str(ROOT), TERMINAL_COPY_SERVER=self.server.url,
                        TERMINAL_COPY_CONFIG_DIR=str(self.config), NO_PROXY="127.0.0.1")
        self.file = self.base / "source c.txt"
        self.file.write_bytes(SAMPLE)

    def command(self, tool, *args, stdin="", cwd=None, env=None, prelude=""):
        script = f"{prelude}from terminal_copy.cli import {tool}; raise SystemExit({tool}())"
        return subprocess.run([sys.executable, "-c", script, *args], input=stdin, text=True,
                              cwd=cwd or self.base, env=env or self.env, capture_output=True, timeout=30)

    def test_collision_then_new_shell_preserves_identity_files_and_bytes(self):
        result = self.command("pushtext", "selection_sort", self.file.name, stdin="taken\naziza\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("That username is taken. Choose another:", result.stderr)
        self.assertEqual(result.stdout.strip(), "pulltext aziza/selection_sort")
        next_run = self.command("pushtext", "next", str(self.file), cwd=ROOT)
        self.assertEqual(next_run.returncode, 0, next_run.stderr)
        self.assertEqual(next_run.stdout.strip(), "pulltext aziza/next")
        self.assertEqual(next_run.stderr, "")
        for item in ("selection_sort", "next"):
            self.assertEqual(self.server.texts[f"/v1/texts/aziza/{item}"], SAMPLE)
        private_key = self.server.owners["aziza"].split()[1]
        self.assertNotIn(private_key, result.stdout + result.stderr + next_run.stdout + next_run.stderr)
        identity = self.config / "identity.json"
        self.assertIn(private_key, identity.read_text())
        if os.name == "posix":
            self.assertEqual(self.config.stat().st_mode & 0o077, 0)
            self.assertEqual(identity.stat().st_mode & 0o077, 0)
        if os.name == "nt":
            script = ("$acl = Get-Acl -LiteralPath $env:IDENTITY_FILE; "
                      "$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value; "
                      "$rules = $acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]); "
                      "if (!($rules | Where-Object {$_.IdentityReference.Value -eq $sid})) {exit 1}; "
                      "if ($rules | Where-Object {$_.IdentityReference.Value -ne $sid}) {exit 1}")
            acl = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                                 env=dict(self.env, IDENTITY_FILE=str(identity)))
            self.assertEqual(acl.returncode, 0)

    def test_accepted_first_write_survives_lost_reply(self):
        self.server.drop = True
        first = self.command("pushtext", "a", self.file.name, stdin="one\n")
        self.assertNotEqual(first.returncode, 0)
        self.assertNotIn("Traceback", first.stderr)
        again = self.command("pushtext", "a", self.file.name)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(self.server.writes[0], self.server.writes[1])

    def test_stats_uses_saved_publisher_key_for_a_read_only_query(self):
        result = self.command("pushtext", "sort", self.file.name, stdin="teacher\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        path = "/v1/texts/teacher/sort/stats"
        for count, label in [(0, "0 pulls"), (1, "1 pull"), (12, "12 pulls")]:
            self.server.texts[path] = f'{{"pulls": {count}}}'.encode()
            result = self.command("pushtext", "--stats", "sort")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, f"teacher/sort: {label}\n")
            self.assertEqual(result.stderr, "")
        self.assertEqual(self.server.reads, [(path, self.server.owners["teacher"])] * 3)
        self.assertEqual(len(self.server.writes), 1)
        for bad_response in (b"{}", b"invalid", b'{"pulls": true}', b'{"pulls": -1}'):
            self.server.texts[path] = bad_response
            result = self.command("pushtext", "--stats", "sort")
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
            self.assertNotIn("Traceback", result.stderr)

    def test_stats_requires_confirmed_identity_without_prompting(self):
        def check_denied():
            result = self.command("pushtext", "--stats", "sort", stdin="never-claim\n")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("publish", result.stderr.lower())
            self.assertNotIn("Choose a username", result.stderr)
            self.assertEqual(self.server.reads, [])
        check_denied()
        self.assertEqual(self.server.writes, [])
        self.server.drop = True
        self.assertNotEqual(self.command("pushtext", "sort", self.file.name, stdin="teacher\n").returncode, 0)
        check_denied()
        self.assertEqual(len(self.server.writes), 1)

    def test_stats_rejects_redirects_and_server_changes(self):
        self.assertEqual(self.command("pushtext", "a", self.file.name, stdin="teacher\n").returncode, 0)
        with service() as other:
            self.server.redirect = other.url + "/v1/texts/teacher/a/stats"
            redirected = self.command("pushtext", "--stats", "a")
            self.assertNotEqual(redirected.returncode, 0)
            self.assertIn("redirect", redirected.stderr.lower())
            changed = self.command("pushtext", "--stats", "a",
                                   env=dict(self.env, TERMINAL_COPY_SERVER=other.url))
            self.assertNotEqual(changed.returncode, 0)
            self.assertIn("another server", changed.stderr)
            self.assertEqual(other.reads, [])
            self.assertEqual(other.writes, [])
            self.assertNotIn(self.server.owners["teacher"].split()[1],
                             redirected.stderr + changed.stderr + redirected.stdout + changed.stdout)

    def test_damaged_saved_identity_is_preserved(self):
        self.assertEqual(self.command("pushtext", "a", self.file.name, stdin="person\n").returncode, 0)
        path = self.config / "identity.json"
        path.write_text("{")
        result = self.command("pushtext", "a", self.file.name, stdin="replace\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("identity", result.stderr.lower())
        self.assertEqual(path.read_text(), "{")
        self.assertEqual(len(self.server.writes), 1)

    def test_concurrent_processes_share_one_first_claim(self):
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(self.command, "pushtext", item, self.file.name, stdin=item + "\n")
                    for item in ("first", "second")]
            results = [job.result() for job in jobs]
        for result in results:
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.server.writes), 2)
        self.assertEqual(len(set(key for path, key, body in self.server.writes)), 1)
        self.assertEqual(len(self.server.owners), 2)  # One fixture owner and one new publisher

    def test_redirect_and_override_cannot_forward_an_existing_identity(self):
        with service() as second:
            self.server.redirect = second.url + "/v1/texts/name/other"
            first = self.command("pushtext", "a", self.file.name, stdin="name\n")
            self.assertNotEqual(first.returncode, 0)
            self.assertNotIn("Traceback", first.stderr)
            self.assertEqual(len(self.server.writes), 1)
            other_run = self.command("pushtext", "a", self.file.name,
                                     env=dict(self.env, TERMINAL_COPY_SERVER=second.url))
            self.assertNotEqual(other_run.returncode, 0)
            self.assertEqual(second.writes, [])
            self.assertEqual(second.reads, [])

    def test_invalid_files_or_ids_are_rejected_before_claim(self):
        for name, data in [("binary", b"a\x00b"), ("invalid", b"\xff"),
                           ("large", b"x" * (256 * 1024 + 1)), ("missing", None)]:
            if data is not None:
                (self.base / name).write_bytes(data)
            result = self.command("pushtext", "ok", name, stdin="one\n")
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("Traceback", result.stderr)
        for bad_id in ("_x", "a/b", "À", "A", "0" * 65, "x.2"):
            result = self.command("pushtext", bad_id, self.file.name, stdin="one\n")
            self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.server.writes, [])
        self.assertFalse(self.config.exists())

    def test_http_external_endpoint_is_rejected_before_claim(self):
        result = self.command("pushtext", "ok", self.file.name, stdin="one\n",
                              env=dict(self.env, TERMINAL_COPY_SERVER="http://classroom.example"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("HTTPS", result.stderr)
        self.assertFalse(self.config.exists())

    @unittest.skipUnless(os.name == "posix", "fixture uses a POSIX executable")
    def test_public_pull_preserves_text_and_errors_leave_clipboard_untouched(self):
        path = "/v1/texts/user/sample"
        clipboard = self.base / "clipboard"
        helper = self.base / "wl-copy"
        helper.write_text('#!/bin/sh\ncat > "$CLIP_RESULT"\n')
        helper.chmod(0o700)
        env = dict(self.env, PATH=str(self.base) + os.pathsep + os.environ["PATH"],
                   WAYLAND_DISPLAY="fixture", CLIP_RESULT=str(clipboard))
        def pull(address):
            return self.command("pulltext", address, env=env,
                                prelude='import sys; sys.platform = "linux"; ')
        for body in (b"", SAMPLE, b"no final newline", b"\xef\xbb\xbfhello\r", b"x" * (256 * 1024)):
            self.server.texts[path] = body
            result = pull("user/sample")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(clipboard.read_bytes(), body)
        clipboard.write_text("existing")
        result = pull("user/missing")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not found", result.stderr.lower())
        for body in (b"\x80", b"\x00", b"x" * (256 * 1024 + 1)):
            self.server.texts[path] = body
            self.assertNotEqual(pull("user/sample").returncode, 0)
        self.server.truncate = True
        self.server.texts[path] = b"truncated contents"
        self.assertNotEqual(pull("user/sample").returncode, 0)
        self.assertTrue(all(key is None for _, key in self.server.reads))
        self.assertFalse(self.config.exists())
        self.assertEqual(clipboard.read_text(), "existing")
