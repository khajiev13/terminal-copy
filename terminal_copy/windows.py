"""Invoke the Windows PowerShell bundled with the operating system."""

import os
import subprocess
from pathlib import Path


def powershell(script, *, data=b"", env=None):
    executable = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    return subprocess.run(
        [str(executable), "-NoLogo", "-NoProfile", "-NonInteractive", "-STA", "-Command",
         "$ErrorActionPreference = 'Stop'; " + script],
        input=data, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        timeout=20, check=True,
    )
