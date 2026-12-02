"""Verify a downloaded Docker kit and paste its output into a native text control."""

import argparse
import hashlib
import io
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

from classroom import paste


class InstallPage(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.kit_href: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "a" and values.get("id") == "docker-client-download":
            if self.kit_href is not None:
                raise ValueError("Install page contains multiple Docker kit links")
            self.kit_href = values.get("href")


def fetch_kit(directory: Path) -> None:
    formula = (Path(__file__).resolve().parents[1] / "Formula/terminal-copy.rb").read_text()

    def field(name: str) -> str:
        match = re.search(rf'^  {name} "([^"]+)"', formula, re.MULTILINE)
        if not match:
            raise ValueError(f"Missing {name} in the public formula")
        return match[1]

    version = field("version")
    wheel_url = field("url")
    origin = urlsplit(wheel_url)
    assert origin.scheme == "https" and origin.netloc
    expected_wheel = origin.path.rsplit("/", 1)[1]
    headers = {"User-Agent": f"terminal-copy/{version} release-check"}
    home = urljoin(wheel_url, "/")
    page = InstallPage()
    with urlopen(Request(home, headers=headers), timeout=45) as response:
        assert urlsplit(response.geturl())[:2] == origin[:2]
        page.feed(response.read().decode("utf-8"))
    page.close()
    if not page.kit_href:
        raise ValueError("Install page did not link the current Docker kit")
    url = urljoin(home, page.kit_href)
    kit = urlsplit(url)
    assert kit[:2] == origin[:2] and not kit.query and not kit.fragment
    assert re.fullmatch(rf"/releases/terminal-copy-docker-{re.escape(version)}(?:-r[1-9][0-9]*)?\.zip",
                        kit.path), f"Unexpected Docker kit for wheel {version}: {kit.path}"
    with urlopen(Request(url, headers=headers), timeout=45) as response:
        assert response.geturl() == url
        data = response.read()
    names = {"Dockerfile", "desktop_bridge.py", "terminal-copy", "terminal-copy.ps1", expected_wheel}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert set(archive.namelist()) == names and len(archive.namelist()) == len(names)
        for name in names:
            (directory / name).write_bytes(archive.read(name))
    assert hashlib.sha256((directory / expected_wheel).read_bytes()).hexdigest() == field("sha256")
    (directory / "terminal-copy").chmod(0o755)
    print(f"Downloaded Docker kit {version} and verified its wheel against the tap formula.", flush=True)


def docker_output_fixture(directory: Path) -> None:
    """Stand in for a Linux container on native runners without a Linux daemon."""
    if sys.platform == "win32":
        # The published PowerShell launcher invokes a real executable with redirected byte streams.
        program = """
using System;
using System.IO;
class DockerOutput {
  public static int Main(string[] args) {
    if (args.Length >= 4 && args[args.Length-3] == "pushtext" && args[args.Length-2] == "--stats"
        && args[args.Length-1] == "demo") {
      string mount = "type=volume,src=" + Environment.GetEnvironmentVariable("TERMINAL_COPY_DOCKER_VOLUME")
                     + ",dst=/var/lib/terminal-copy";
      if (Array.IndexOf(args, mount) < 0) return 2;
      Console.WriteLine(Environment.GetEnvironmentVariable("TC_FIXTURE_STATS"));
      return 0;
    }
    if (args.Length < 3 || args[args.Length-3] != "/opt/terminal-copy/desktop_bridge.py") return 2;
    if (args[args.Length-1].EndsWith("/missing")) return 1;
    using (var text = File.OpenRead(Environment.GetEnvironmentVariable("TC_FIXTURE")))
      text.CopyTo(Console.OpenStandardOutput());
    return 0;
  }
}
"""
        (directory / "fixture.cs").write_text(program, encoding="utf-8")
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        "Add-Type -Path fixture.cs -OutputAssembly docker.exe -OutputType ConsoleApplication"],
                       cwd=directory, check=True)
    else:
        stub = directory / "docker"
        stub.write_text('#!/bin/sh\nfor arg do last="$arg"; done\n'
                        'case "$*" in *" pushtext --stats demo") echo "$TC_FIXTURE_STATS"; exit 0;; esac\n'
                        'case "$last" in */missing) exit 1;; esac\ncat "$TC_FIXTURE"\n')
        stub.chmod(0o755)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host-bridge-only", action="store_true",
                        help="Use controlled container stdout while testing the real host clipboard launcher.")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="docker-classroom-") as name:
        directory = Path(name)
        kit = directory / "kit"
        kit.mkdir()
        fetch_kit(kit)
        sample = directory / "source file.txt"
        source = "\t// café λ 🍏\r\nlast line\n\n".encode()
        sample.write_bytes(source)
        unique = secrets.token_hex(6)
        account = "docker-check-" + unique
        image = "terminal-copy-check:" + unique
        volume = "terminal-copy-check-" + unique
        env = dict(os.environ, TERMINAL_COPY_DOCKER_IMAGE=image, TERMINAL_COPY_DOCKER_VOLUME=volume)
        env.pop("TERMINAL_COPY_SERVER", None)
        env.pop("TERMINAL_COPY_DOCKER_NETWORK", None)
        if args.host_bridge_only:
            docker_output_fixture(directory)
            paths = [str(directory), env["PATH"]]
            if sys.platform == "win32":
                # Two applications match even if the runner happens to have no system Docker.
                # Selecting the second executable would run where.exe and produce no snippet.
                second = directory / "second Docker installation"
                second.mkdir()
                shutil.copyfile(Path(os.environ["SystemRoot"]) / "System32" / "where.exe",
                                second / "docker.exe")
                paths.insert(1, str(second))
            env.update(PATH=os.pathsep.join(paths), TC_FIXTURE=str(sample),
                       TC_FIXTURE_STATS=account + "/demo: 1 pull")
        else:
            subprocess.run(["docker", "build", "-t", image, str(kit)], check=True, timeout=360)

        try:
            if sys.platform == "win32":
                launchers = [[shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                              str(kit / "terminal-copy.ps1")] for shell in ("powershell", "pwsh")]
            else:
                launchers = [[str(kit / "terminal-copy")]]
            for launcher in launchers:
                address = account + "/demo"
                if not args.host_bridge_only:
                    result = subprocess.run([*launcher, "pushtext", "demo", str(sample)], env=env,
                                            input=(account + "\n").encode(), capture_output=True,
                                            timeout=120, cwd=directory)
                    assert result.returncode == 0, result.stderr.decode(errors="replace")
                    assert result.stdout.strip() == ("pulltext " + address).encode()
                subprocess.run([*launcher, "pulltext", address], env=env, cwd=directory,
                               timeout=90, check=True)
                # GUI editors normalize platform newlines, including a source with mixed LF and CRLF.
                expected = source.replace(b"\r\n", b"\n")
                assert paste().replace(b"\r\n", b"\n") == expected
                stats = subprocess.run([*launcher, "pushtext", "--stats", "demo"], env=env, cwd=directory,
                                       capture_output=True, timeout=90, check=True)
                assert stats.stdout.strip() == (address + ": 1 pull").encode(), stats.stdout
                missing = subprocess.run([*launcher, "pulltext", account + "/missing"], env=env,
                                         cwd=directory, timeout=90)
                assert missing.returncode != 0
                assert paste().replace(b"\r\n", b"\n") == expected
        finally:
            if not args.host_bridge_only:
                subprocess.run(["docker", "volume", "rm", volume], check=False)
                subprocess.run(["docker", "image", "rm", image], check=False)
        mode = "host launcher with controlled container stdout" if args.host_bridge_only else "real Docker client and public service"
        print(f"Passed native editor paste and failed-pull preservation using {mode}.")


if __name__ == "__main__":
    main()
