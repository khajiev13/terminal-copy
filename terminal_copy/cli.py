import argparse
import http.client
import ipaddress
import json
import os
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import replace
from pathlib import Path
from typing import Optional

from . import identity
from .clipboard import copy_text


MAX_BYTES = 256 * 1024
NAME_HINT = "Use 1–64 lowercase ASCII letters, digits, underscores or hyphens, starting with a letter or digit."


class ServiceError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def service_url():
    url = os.environ.get("TERMINAL_COPY_SERVER")
    if url is None:
        url = Path(__file__).with_name("endpoint.txt").read_text(encoding="ascii").strip()
    parsed = urllib.parse.urlsplit(url)
    host = parsed.hostname
    if (not host or parsed.username is not None or parsed.password is not None or parsed.query
            or parsed.fragment or "\\" in url or any(c.isspace() or not c.isprintable() for c in url)):
        raise ValueError("Set TERMINAL_COPY_SERVER to the HTTPS service address.")
    if parsed.scheme != "https":
        try:
            is_local = ipaddress.ip_address(host).is_loopback
        except ValueError:
            is_local = host == "localhost"
        if parsed.scheme != "http" or not is_local:
            raise ValueError("The service address requires HTTPS. Local tests may use loopback HTTP.")
    # Accessing port validates its syntax and range before we create an identity.
    _ = parsed.port
    return url.rstrip("/")


def validated_text(data):
    if len(data) > MAX_BYTES:
        raise ValueError("The text exceeds the 256 KiB limit.")
    if b"\0" in data:
        raise ValueError("The text contains a NUL character. Use a UTF-8 text file.")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("The text must be valid UTF-8.") from exc


def transfer(server: str, address: str, data: Optional[bytes] = None,
             token: Optional[str] = None) -> Optional[str]:
    request = urllib.request.Request(server + "/v1/texts/" + address, data=data,
                                     headers={"User-Agent": "Terminal-Copy/1 (classroom CLI)"},
                                     method="GET" if data is None else "PUT")
    if token is not None:
        request.add_unredirected_header("Authorization", "Bearer " + token)
    if data is not None:
        request.add_header("Content-Type", "text/plain; charset=utf-8")
    handlers = [NoRedirect()]
    if server.startswith("http:"):
        handlers.append(urllib.request.ProxyHandler({}))  # Keep loopback test traffic local.
    opener = urllib.request.build_opener(*handlers)
    try:
        try:
            with opener.open(request, timeout=15) as response:
                if data is not None:
                    if response.status not in (200, 201):
                        raise ServiceError(response.status, f"Unexpected publish response (HTTP {response.status}).")
                    return
                if response.status != 200:
                    raise ServiceError(response.status, f"Unexpected download response (HTTP {response.status}).")
                body = response.read(MAX_BYTES + 1)
                advertised = response.headers.get("Content-Length")
                if len(body) <= MAX_BYTES and advertised is not None and advertised != str(len(body)):
                    raise ValueError("The download was incomplete. Try pulling again.")
                return validated_text(body)
        except urllib.error.HTTPError as exc:
            with exc:
                message = f"The service returned HTTP {exc.code}."
                if 300 <= exc.code < 400:
                    message = "The service redirected the request. Check the configured service address."
                else:
                    try:
                        error = json.loads(exc.read(2048)).get("error")
                        if isinstance(error, str) and error and error.isprintable():
                            message = error.replace(token, "[private key]") if token else error
                    except (ValueError, AttributeError):
                        pass
                raise ServiceError(exc.code, message) from exc
    except (OSError, http.client.HTTPException) as exc:
        raise ValueError("Could not reach the text service or finish the transfer. Check the connection and retry.") from exc


def choose_username(prompt):
    while True:
        print(prompt, file=sys.stderr, end=" ", flush=True)
        line = sys.stdin.readline()
        if not line:
            raise ValueError("A username is required for the first push.")
        name = line.strip()
        if identity.NAME.fullmatch(name):
            return name
        print(NAME_HINT, file=sys.stderr)
        prompt = "Choose a username:"


def publish(server, snippet, data):
    directory = identity.config_dir()
    with identity.setup_lock(directory):
        owner = identity.load(directory, server)
        prompt = "Choose a username:"
        while owner is None or not owner.confirmed:
            if owner is None:
                name = choose_username(prompt)
                owner = identity.Identity(server, name, secrets.token_urlsafe(32), False)
                # If the server accepts the write and the reply is lost, retry with this key.
                identity.save(directory, owner)
            try:
                transfer(server, f"{owner.username}/{snippet}", data, owner.token)
            except ServiceError as exc:
                if exc.status != 409:
                    raise
                owner = None
                prompt = "That username is taken. Choose another:"
                continue
            identity.save(directory, replace(owner, confirmed=True))
            return owner.username
    # Established publishers can update different snippets concurrently.
    transfer(server, f"{owner.username}/{snippet}", data, owner.token)
    return owner.username


def show_pull_count(server: str, snippet: str) -> None:
    directory = identity.config_dir()
    with identity.setup_lock(directory):
        owner = identity.load(directory, server)
    if owner is None or not owner.confirmed:
        raise ValueError("Publish a file successfully from this computer before requesting pull counts.")
    address = f"{owner.username}/{snippet}"
    body = transfer(server, address + "/stats", token=owner.token)
    try:
        stats = json.loads(body or "")
    except (ValueError, RecursionError) as exc:
        raise ValueError("The service returned an invalid pull count.") from exc
    count = stats.get("pulls") if isinstance(stats, dict) else None
    if type(count) is not int or count < 0:
        raise ValueError("The service returned an invalid pull count.")
    unit = "pull" if count == 1 else "pulls"
    print(f"{address}: {count} {unit}")


def pushtext():
    parser = argparse.ArgumentParser(prog="pushtext", description="Publish a UTF-8 text file or check its pull count.")
    parser.add_argument("id", metavar="ID")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("file", metavar="FILE", nargs="?", type=Path)
    action.add_argument("--stats", action="store_true", help="Show the pull count for your snippet.")
    args = parser.parse_args()
    try:
        if not identity.NAME.fullmatch(args.id):
            raise ValueError("Invalid snippet ID. " + NAME_HINT)
        if args.stats:
            show_pull_count(service_url(), args.id)
            return 0
        with args.file.open("rb") as source:
            data = source.read(MAX_BYTES + 1)
        validated_text(data)
        username = publish(service_url(), args.id, data)
        print(f"pulltext {username}/{args.id}")
        return 0
    except (ValueError, OSError) as exc:
        print(f"pushtext: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\npushtext: Cancelled.", file=sys.stderr)
        return 1


def pulltext():
    parser = argparse.ArgumentParser(prog="pulltext", description="Copy published text to the desktop clipboard.")
    parser.add_argument("address", metavar="USER/ID")
    args = parser.parse_args()
    try:
        parts = args.address.split("/")
        if len(parts) != 2 or not all(identity.NAME.fullmatch(part) for part in parts):
            raise ValueError("Use a USER/ID address. " + NAME_HINT)
        text = transfer(service_url(), args.address)
        copy_text(text)
        print(f"Copied {args.address} to the clipboard.")
        return 0
    except (ValueError, OSError) as exc:
        print(f"pulltext: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\npulltext: Cancelled.", file=sys.stderr)
        return 1
