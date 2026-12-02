import hashlib
import zipfile
from pathlib import Path

import pytest

from tools.build_release import publish_wheel, write_docker_bundle


def test_next_kit_uses_the_matching_image_tag_on_both_desktops(tmp_path):
    source = Path(__file__).resolve().parents[1] / "packaging/docker-client"
    wheel = tmp_path / "terminal_copy-1.2.3-py3-none-any.whl"
    wheel.write_bytes(b"new release")
    kit = tmp_path / "test.zip"
    write_docker_bundle(source, wheel, kit)
    with zipfile.ZipFile(kit) as archive:
        for launcher in ("terminal-copy", "terminal-copy.ps1"):
            assert b"terminal-copy-client:1.2.3" in archive.read(launcher)


def test_published_wheel_stays_intact_on_a_changed_rebuild(tmp_path):
    old = tmp_path / "release.whl"
    old.write_bytes(b"already distributed")
    desired_hash = hashlib.sha256(old.read_bytes()).hexdigest()
    rebuilt = tmp_path / "rebuilt.whl"
    rebuilt.write_bytes(b"different")
    with pytest.raises(ValueError, match="published"):
        publish_wheel(rebuilt, old, desired_hash)
    assert old.read_bytes() == b"already distributed"


def test_docker_kit_contains_the_wheel_and_only_its_launch_files(tmp_path):
    source = tmp_path / "kit"
    source.mkdir()
    files = ["Dockerfile", "desktop_bridge.py", "terminal-copy", "terminal-copy.ps1"]
    for name in files + [".env"]:
        (source / name).write_text(name)
    wheel = tmp_path / "terminal_copy-0.1.1-py3-none-any.whl"
    wheel.write_bytes(b"example wheel")
    target = tmp_path / "kit.zip"
    write_docker_bundle(source, wheel, target)
    first = target.read_bytes()
    write_docker_bundle(source, wheel, target)
    assert target.read_bytes() == first
    with zipfile.ZipFile(target) as archive:
        assert set(archive.namelist()) == set(files + [wheel.name])
        assert archive.read(wheel.name) == wheel.read_bytes()
        assert archive.getinfo("terminal-copy").external_attr >> 16 & 0o100
    (source / "terminal-copy").write_text("updated launcher")
    with pytest.raises(ValueError, match="published"):
        write_docker_bundle(source, wheel, target, hashlib.sha256(first).hexdigest())
    assert target.read_bytes() == first
