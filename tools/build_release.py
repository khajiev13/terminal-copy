"""Build the client wheel, installation page and Homebrew formula for one release."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import tomllib
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
TAP = "khajiev13/tap/terminal-copy"
DOCKER_FILES = ("Dockerfile", "desktop_bridge.py", "terminal-copy", "terminal-copy.ps1")


def publish_wheel(built: Path, destination: Path, published_hash: str | None) -> str:
    """Reject a changed rebuild before modifying any distributed artifact."""
    data = built.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if published_hash and digest != published_hash:
        raise ValueError(f"Rebuild differs from the published digest for {destination.name}.")
    if destination.exists() and destination.read_bytes() != data:
        raise ValueError(f"Existing wheel differs. Bump the release version before publishing {destination.name}.")
    if not destination.exists():
        destination.write_bytes(data)
    return digest


def write_docker_bundle(source: Path, wheel: Path, destination: Path,
                        published_hash: str | None = None) -> None:
    """Pack the exact release wheel and desktop launchers into a reproducible ZIP."""
    version = wheel.name.split("-")[1].encode("ascii")
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as temporary:
        tmp_path = Path(temporary.name)
    try:
        with zipfile.ZipFile(tmp_path, "w") as archive:
            for file in [*(source / name for name in DOCKER_FILES), wheel]:
                member = zipfile.ZipInfo(file.name, date_time=(2024, 1, 1, 0, 0, 0))
                member.create_system = 3
                permissions = 0o755 if file.name == "terminal-copy" else 0o644
                member.external_attr = (0o100000 | permissions) << 16
                data = file.read_bytes()
                if file.name in {"terminal-copy", "terminal-copy.ps1"}:
                    data = data.replace(b"@@VERSION@@", version)
                archive.writestr(member, data, compress_type=zipfile.ZIP_DEFLATED)
        if published_hash and hashlib.sha256(tmp_path.read_bytes()).hexdigest() != published_hash:
            raise ValueError(f"Rebuild differs from the published digest for {destination.name}.")
        tmp_path.chmod(0o644)
        tmp_path.replace(destination)
    finally:
        tmp_path.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--brew-live", action="store_true", help="Show the verified public tap on the install page.")
    args = parser.parse_args()
    base = (ROOT / "terminal_copy/endpoint.txt").read_text().strip().rstrip("/")
    if urlsplit(base).scheme != "https" or not urlsplit(base).hostname:
        parser.error("The release requires a public HTTPS endpoint.")
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    filename = f"terminal_copy-{version}-py3-none-any.whl"
    site = ROOT / "site"
    releases = site / "releases"
    releases.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        shutil.copy(ROOT / "pyproject.toml", stage)
        shutil.copy(ROOT / "LICENSE", stage)
        shutil.copytree(ROOT / "terminal_copy", stage / "terminal_copy", ignore=shutil.ignore_patterns("__pycache__"))
        env = dict(os.environ, SOURCE_DATE_EPOCH="1704067200")
        subprocess.run(["uv", "build", "--wheel", "--out-dir", str(stage / "dist")], cwd=stage, env=env, check=True)
        manifest = json.loads((ROOT / "packaging/released-artifacts.json").read_text())
        digest = publish_wheel(stage / "dist" / filename, releases / filename, manifest.get(filename))
    wheel_url = f"{base}/releases/{filename}"
    kit_source = ROOT / "packaging/docker-client"
    revision = int((kit_source / "revision.txt").read_text(encoding="ascii").strip())
    if revision < 1:
        raise ValueError("The Docker kit revision must be positive.")
    suffix = "" if revision == 1 else f"-r{revision}"
    bundle = releases / f"terminal-copy-docker-{version}{suffix}.zip"
    write_docker_bundle(kit_source, releases / filename, bundle, manifest.get(bundle.name))
    formula = (ROOT / "packaging/terminal-copy.rb.in").read_text()
    formulas = ROOT / "packaging/tap/Formula"
    formulas.mkdir(parents=True, exist_ok=True)
    (formulas / "terminal-copy.rb").write_text(formula.replace("@@WHEEL@@", wheel_url).replace("@@SHA@@", digest)
                                               .replace("@@VERSION@@", version).replace("@@BASE@@", base))
    page = (ROOT / "packaging/install.html").read_text()
    brew = (f'<h3>Homebrew on macOS or Linux</h3><p>Install the client directly from the project tap.</p>'
            f'<pre><code>brew install {TAP}</code></pre>') if args.brew_live else ""
    (site / "index.html").write_text(page.replace("@@WHEEL@@", wheel_url).replace("@@VERSION@@", version)
                                    .replace("@@BREW@@", brew).replace("@@DOCKER@@", f"{base}/releases/{bundle.name}"))
    print(f"{filename}  sha256 {digest}")


if __name__ == "__main__":
    main()
