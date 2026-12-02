"""Private, crash-recoverable publisher credentials."""

import errno
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

from .windows import powershell


NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")


@dataclass(frozen=True)
class Identity:
    server: str
    username: str
    token: str
    confirmed: bool


def config_dir():
    override = os.environ.get("TERMINAL_COPY_CONFIG_DIR")
    if override:
        return Path(override).expanduser().absolute()
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "terminal-copy"


_WINDOWS_PRIVATE_DIR = """
$path = $env:TERMINAL_COPY_IDENTITY_PATH
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User
$security = New-Object Security.AccessControl.DirectorySecurity
$security.SetOwner($sid)
$security.SetSecurityDescriptorSddlForm("D:P(A;OICI;FA;;;" + $sid.Value + ")")
[void][IO.Directory]::CreateDirectory($path, $security)
$allowed = @($sid.Value, 'S-1-5-18', 'S-1-5-32-544')
foreach ($file in @($path, [IO.Path]::Combine($path, 'identity.json'), [IO.Path]::Combine($path, 'identity.lock'))) {
    if (!(Test-Path -LiteralPath $file)) { continue }
    $item = Get-Item -LiteralPath $file -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked identity path' }
    $acl = $item.GetAccessControl()
    if ($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -notin $allowed) { throw 'Unsafe owner' }
    $rules = $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])
    if (!$rules.Count) { throw 'Missing private ACL' }
    foreach ($rule in $rules) {
        if ($rule.AccessControlType -eq 'Allow' -and $rule.IdentityReference.Value -notin $allowed) {
            throw 'Shared identity path'
        }
    }
}
"""


def _prepare(directory):
    if os.name == "nt":
        directory.parent.mkdir(parents=True, exist_ok=True)
        try:
            powershell(_WINDOWS_PRIVATE_DIR, env=dict(os.environ, TERMINAL_COPY_IDENTITY_PATH=str(directory)))
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("Could not secure the identity folder. Choose a private local configuration directory.") from exc
    else:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError("The identity folder must be owned by you and writable only by you.")


@contextmanager
def setup_lock(directory):
    """Serialize the first prompt, durable pending key, and claim across CLI processes."""
    _prepare(directory)
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(directory / "identity.lock", flags, 0o600)
    try:
        if os.name == "nt":
            import msvcrt
            while True:
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno != errno.EACCES:
                        raise
                    time.sleep(.1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def load(directory, server):
    path = directory / "identity.json"
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or (os.name == "posix" and
                                         (info.st_uid != os.getuid() or info.st_mode & 0o077)):
        raise ValueError("The identity file requires private owner-only permissions.")
    try:
        with path.open(encoding="utf-8") as file:
            identity = Identity(**json.loads(file.read(8192)))
        if (not NAME.fullmatch(identity.username) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", identity.token)
                or type(identity.confirmed) is not bool):
            raise ValueError
    except (ValueError, TypeError) as exc:
        raise ValueError("The saved identity is damaged. Restore identity.json from your private backup.") from exc
    if identity.server != server:
        raise ValueError("This identity belongs to another server. Use a separate TERMINAL_COPY_CONFIG_DIR.")
    return identity


def save(directory, identity):
    fd, temporary = tempfile.mkstemp(dir=directory, prefix=".identity-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(asdict(identity), file)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, directory / "identity.json")
        if os.name == "posix":
            parent_fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(parent_fd)
            finally:
                os.close(parent_fd)
    finally:
        Path(temporary).unlink(missing_ok=True)
