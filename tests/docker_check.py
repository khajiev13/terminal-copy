"""Run with python3 tests/docker_check.py on the Docker host, from any directory."""

import hashlib
import json
import os
import secrets
import subprocess
import tempfile
from pathlib import Path
from typing import cast
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    project = "terminal-copy-check-" + uuid4().hex[:12]
    env = dict(os.environ, TERMINAL_COPY_PORT="0")
    cmd = ["docker", "compose", "-p", project, "-f", "compose.yaml",
           "-f", "deploy/compose.local.yaml", "--profile", "client"]
    http = build_opener(ProxyHandler({}))

    def compose(*args: str, input_data: bytes | None = None,
                capture: bool = False) -> bytes:
        result = subprocess.run([*cmd, *args], check=True, cwd=ROOT, env=env,
                                input=input_data, stdout=subprocess.PIPE if capture else None)
        return result.stdout or b""

    def start() -> str:
        compose("up", "-d", "--wait", "--wait-timeout", "150", "app")
        address = compose("port", "app", "8000", capture=True).strip().decode("ascii")
        assert address.startswith("127.0.0.1:"), f"Unexpected local port binding: {address}"
        return "http://" + address

    def get(url: str) -> bytes:
        with http.open(url, timeout=12) as response:
            assert response.status == 200
            return cast(bytes, response.read())

    def publish(source: Path, first: bool = False) -> None:
        command = compose(
            "run", "--rm", "--no-deps", "-T", "-v", f"{source}:/tmp/source.txt:ro",
            "cli", "pushtext", "class", "/tmp/source.txt",
            input_data=b"teacher\n" if first else b"", capture=True,
        )
        assert command.strip() == b"pulltext teacher/class", command

    def read_with_client() -> bytes:
        return compose("run", "--rm", "--no-deps", "-T", "cli", "python",
                       "/opt/terminal-copy/desktop_bridge.py", "teacher/class", capture=True)

    def check_count(expected: bytes) -> None:
        actual = compose("run", "--rm", "--no-deps", "-T", "cli",
                         "pushtext", "--stats", "class", capture=True)
        assert actual.strip() == expected, actual

    print(f"Testing isolated Compose project {project}", flush=True)
    try:
        compose("build", "app", "cli")
        base = start()
        assert b"<html" in get(base + "/").lower()
        digests = json.loads((ROOT / "packaging/released-artifacts.json").read_text(encoding="utf-8"))
        version = compose("run", "--rm", "--no-deps", "-T", "cli", "python", "-c",
                          "from importlib.metadata import version; print(version('terminal-copy'))",
                          capture=True).decode("ascii").strip()
        assert f"terminal_copy-{version}-py3-none-any.whl" in digests, (
            f"The installed client {version} is missing from the canonical release manifest"
        )
        for filename, expected in digests.items():
            actual = hashlib.sha256(get(base + "/releases/" + filename)).hexdigest()
            assert actual == expected, f"{filename}: built {actual}, expected {expected}"
            print(f"{filename}  sha256 {actual}", flush=True)

        with tempfile.TemporaryDirectory(prefix="terminal-copy-fixture-") as temp:
            source = Path(temp) / "class.txt"
            text = "\tfirst ☕\r\n\n".encode()
            source.write_bytes(text)
            source.chmod(0o644)
            publish(source, first=True)
            path = "/v1/texts/teacher/class"
            assert get(base + path) == text
            check_count(b"teacher/class: 0 pulls")
            assert read_with_client() == text
            check_count(b"teacher/class: 1 pull")

            other = Request(base + path, method="PUT", data=b"other publisher",
                            headers={"Authorization": "Bearer " + secrets.token_urlsafe(32)})
            try:
                with http.open(other, timeout=12):
                    raise AssertionError("A different publisher overwrote the claimed username")
            except HTTPError as exc:
                with exc:
                    assert exc.code == 409 and json.load(exc)["error"]
            assert get(base + path) == text

            # Remove both containers, preserve their named volumes, and start new containers.
            services = ("app", "mongodb")
            original = [compose("ps", "-q", name, capture=True).strip() for name in services]
            compose("down")
            base = start()
            new = [compose("ps", "-q", name, capture=True).strip() for name in services]
            assert all(before and after and before != after for before, after in zip(original, new))
            assert get(base + path) == text
            check_count(b"teacher/class: 1 pull")
            assert read_with_client() == text
            source.write_bytes(b"updated after restart\n")
            publish(source)
            assert get(base + path) == source.read_bytes()
            check_count(b"teacher/class: 2 pulls")
        print("Passed wheel hashes, packaged publish and pull, ownership and restart persistence.",
              flush=True)
    finally:
        # The random project owns every resource removed here.
        compose("down", "--volumes", "--rmi", "local")


if __name__ == "__main__":
    main()
