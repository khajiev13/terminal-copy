import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from test_client import ROOT, SAMPLE, service


BUNDLE = ROOT / "packaging/docker-client"


class DockerClientTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "uses a POSIX stand-in for the Docker executable")
    def test_stats_uses_the_publisher_volume_and_forwards_output_and_exit_code(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("docker", "docker.exe"):
                stub = root / name
                stub.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$ARGS_LOG"\n'
                                'if [ "$FIXTURE_EXIT" -eq 0 ]; then echo "teacher/demo: 2 pulls"; fi\n'
                                'exit "$FIXTURE_EXIT"\n')
                stub.chmod(0o700)
            log = root / "docker-args"
            env = dict(os.environ, ARGS_LOG=str(log), PATH=directory + os.pathsep + os.environ["PATH"],
                       TERMINAL_COPY_DOCKER_VOLUME="class-owner", TERMINAL_COPY_DOCKER_IMAGE="class-client",
                       TC_LAUNCHER=str(BUNDLE / "terminal-copy.ps1"))
            launchers = [["sh", str(BUNDLE / "terminal-copy"), "pushtext", "--stats", "demo"]]
            if shell := shutil.which("pwsh"):
                launchers.extend((
                    [shell, "-NoProfile", "-File", env["TC_LAUNCHER"], "pushtext", "--stats", "demo"],
                    [shell, "-NoProfile", "-Command", "& $env:TC_LAUNCHER pushtext --stats demo; exit $LASTEXITCODE"],
                ))
            for command in launchers:
                for expected in (0, 4):
                    with self.subTest(command=command, expected=expected):
                        result = subprocess.run(command, env=dict(env, FIXTURE_EXIT=str(expected)),
                                                capture_output=True, cwd=directory)
                        self.assertEqual(result.returncode, expected, result.stderr)
                        self.assertEqual(result.stdout, b"teacher/demo: 2 pulls\n" if expected == 0 else b"")
                        args = log.read_text().splitlines()
                        self.assertEqual(args[-4:], ["class-client", "pushtext", "--stats", "demo"])
                        self.assertIn("type=volume,src=class-owner,dst=/var/lib/terminal-copy", args)
                        self.assertFalse(any("/input/source" in arg for arg in args))

    @unittest.skipUnless(os.name == "nt" and os.environ.get("TERMINAL_COPY_TEST_DESKTOP") == "1",
                         "requires a disposable Windows desktop clipboard")
    def test_windows_launcher_preserves_unicode_and_failed_pull(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            # Substitute the CLI executable so Windows PowerShell 5.1's native byte
            # handling and the real Windows clipboard can run on hosted Windows VMs.
            compile_fixture = """
$ErrorActionPreference = 'Stop'
Add-Type -OutputType ConsoleApplication -OutputAssembly "$env:FAKE_DIR\\docker.exe" -TypeDefinition @'
using System;
using System.IO;
public class DockerFixture {
    public static int Main(string[] args) {
        using (Stream input = File.OpenRead(Environment.GetEnvironmentVariable("FAKE_TEXT"))) {
            input.CopyTo(Console.OpenStandardOutput());
        }
        return int.Parse(Environment.GetEnvironmentVariable("FAKE_STATUS"));
    }
}
'@
"""
            source = root / "bytes"
            base = dict(os.environ, FAKE_DIR=directory, FAKE_TEXT=str(source),
                        PATH=directory + os.pathsep + os.environ["PATH"])
            ps = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass"]
            subprocess.run([*ps, "-Command", compile_fixture], check=True, env=base)
            command = [*ps, "-File", str(BUNDLE / "terminal-copy.ps1"), "pulltext", "user/demo"]
            read = ("Add-Type -AssemblyName System.Windows.Forms; $s=[Windows.Forms.Clipboard]::GetText(); "
                    "$b=[Text.Encoding]::UTF8.GetBytes($s); [Console]::OpenStandardOutput().Write($b,0,$b.Length)")
            for data, code, expected in [(SAMPLE, 0, SAMPLE.replace(b"next\n\n", b"next\r\n\r\n")),
                                         (b"discard", 1, SAMPLE.replace(b"next\n\n", b"next\r\n\r\n")),
                                         (b"", 0, b"")]:
                source.write_bytes(data)
                completed = subprocess.run(command, env=dict(base, FAKE_STATUS=str(code)), capture_output=True)
                self.assertEqual(completed.returncode, code, completed.stderr)
                contents = subprocess.run([*ps, "-STA", "-Command", read], capture_output=True, check=True)
                self.assertEqual(contents.stdout, expected)

    @unittest.skipUnless(os.name == "posix" and os.environ.get("TERMINAL_COPY_TEST_DOCKER") == "1",
                         "requires Docker and the built release client image")
    def test_real_docker_launchers_share_private_identity_and_copy_after_success(self):
        image = os.environ.get("TERMINAL_COPY_DOCKER_IMAGE", "terminal-copy-client:0.1.2")
        volume = "terminal-copy-client-test-" + uuid4().hex
        fixture = """
import sys
from http.server import ThreadingHTTPServer
sys.path.insert(0, '/tmp')
from test_client import TextService
server = ThreadingHTTPServer(('127.0.0.1', 8899), TextService)
server.owners = {'taken': 'other'}
server.writes, server.reads, server.texts = [], [], {}
server.redirect, server.drop, server.truncate = None, False, False
server.serve_forever()
"""
        def docker(*args):
            return subprocess.run(["docker", *args], capture_output=True, check=True, timeout=45)
        docker("volume", "create", volume)
        self.addCleanup(docker, "volume", "rm", volume)
        container = docker("run", "-d", "--rm", "--network", "none", "--read-only", "--cap-drop", "ALL",
                           "-v", f"{ROOT / 'tests/test_client.py'}:/tmp/test_client.py:ro",
                           image, "python", "-c", fixture).stdout.decode().strip()
        self.addCleanup(docker, "stop", "-t", "1", container)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, code in {"uname": "echo Linux", "wl-copy": '/bin/cat > "$CLIP_RESULT"'}.items():
                tool = root / name
                tool.write_text("#!/bin/sh\n" + code + "\n")
                tool.chmod(0o700)
            env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"],
                       CLIP_RESULT=str(root / "clipboard"), WAYLAND_DISPLAY="fixture",
                       TERMINAL_COPY_DOCKER_IMAGE=image, TERMINAL_COPY_DOCKER_VOLUME=volume,
                       TERMINAL_COPY_DOCKER_NETWORK="container:" + container,
                       TERMINAL_COPY_SERVER="http://127.0.0.1:8899", TMPDIR=directory)
            def launch(*args, stdin=b""):
                return subprocess.run([str(BUNDLE / "terminal-copy"), *args], cwd=directory,
                                      input=stdin, env=env, capture_output=True, timeout=45)
            source = root / "file with spaces.c"
            source.write_bytes(SAMPLE)
            source.chmod(0o600)
            first = launch("pushtext", "demo", source.name, stdin=b"taken\nreader\n")
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual(first.stdout.strip(), b"pulltext reader/demo")
            for data in (SAMPLE, b"", b"updated"):
                source.write_bytes(data)
                again = launch("pushtext", "demo", source.name)
                self.assertEqual(again.returncode, 0, again.stderr)
                result = launch("pulltext", "reader/demo")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((root / "clipboard").read_bytes(), data)
            self.assertNotEqual(launch("pulltext", "reader/missing").returncode, 0)
            self.assertEqual((root / "clipboard").read_bytes(), b"updated")

    def test_container_download_writes_exact_bytes_only_after_validation(self):
        with service() as server:
            path = "/v1/texts/teacher/demo"
            for body, success in [(SAMPLE, True), (b"", True), (b"abc\0", False), (b"\xff", False)]:
                server.texts[path] = body
                result = subprocess.run(
                    [sys.executable, str(BUNDLE / "desktop_bridge.py"), "teacher/demo"],
                    env=dict(os.environ, PYTHONPATH=str(ROOT), TERMINAL_COPY_SERVER=server.url),
                    capture_output=True,
                )
                self.assertEqual(result.returncode == 0, success, result.stderr)
                self.assertEqual(result.stdout, body if success else b"")
            self.assertTrue(all(key is None for _, key in server.reads))

    @unittest.skipUnless(os.name == "posix", "tests a POSIX launcher")
    def test_host_updates_clipboard_only_after_successful_docker_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, script in {
                "docker": 'printf "partial on failure"; exit "$FIXTURE_EXIT"',
                "wl-copy": '/bin/cat > "$CLIP_RESULT"',
                "uname": 'echo Linux',
            }.items():
                helper = root / name
                helper.write_text("#!/bin/sh\n" + script + "\n")
                helper.chmod(0o700)
            clipboard = root / "clipboard"
            clipboard.write_bytes(b"previous")
            env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"],
                       WAYLAND_DISPLAY="fixture", CLIP_RESULT=str(clipboard), TMPDIR=directory)
            cmd = ["sh", str(BUNDLE / "terminal-copy"), "pulltext", "teacher/demo"]
            fail = subprocess.run(cmd, env=dict(env, FIXTURE_EXIT="1"), capture_output=True)
            self.assertNotEqual(fail.returncode, 0)
            self.assertEqual(clipboard.read_bytes(), b"previous")
            ok = subprocess.run(cmd, env=dict(env, FIXTURE_EXIT="0"), capture_output=True)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(clipboard.read_bytes(), b"partial on failure")
            self.assertEqual(set(p.name for p in root.iterdir()), {"docker", "wl-copy", "uname", "clipboard"})
