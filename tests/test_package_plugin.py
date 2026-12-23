import hashlib
import json
import shutil
import subprocess
import zipfile

import pytest

from maibot_plugin_bilibili.tools.package_plugin import package_plugin


@pytest.fixture
def repository(tmp_path):
    git = shutil.which("git")
    if not git:
        pytest.skip("需要 Git")
    root = tmp_path / "repository"
    root.mkdir()
    def run(*args):
        subprocess.check_call([git, "-C", str(root), *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    run("init")
    run("config", "user.email", "test@example.invalid")
    run("config", "user.name", "Package Test")
    run("config", "core.autocrlf", "false")
    (root / "_manifest.json").write_text(json.dumps({"version": "1.4.0"}), encoding="utf-8")
    (root / "content.bin").write_bytes(bytes(range(256)))
    hashes = [hashlib.sha256(path.read_bytes()).hexdigest() + "  " + path.name for path in root.iterdir() if path.is_file()]
    (root / "CONTENTS.sha256").write_text("\n".join(sorted(hashes)) + "\n", encoding="utf-8")
    run("add", ".")
    run("commit", "-m", "fixture")
    return root, git, run


def test_package_validates_bytes_crc_and_digest(repository, tmp_path):
    root, git, _ = repository
    target = package_plugin(root, tmp_path / "output", git)
    assert target.name == "maibot-plugin-bilibili-1.4.0.zip"
    with zipfile.ZipFile(target) as archive:
        assert archive.testzip() is None
        assert archive.read("content.bin") == bytes(range(256))
    assert target.with_suffix(".zip.sha256").read_text().split()[0] == hashlib.sha256(target.read_bytes()).hexdigest()


@pytest.mark.parametrize("untracked", [False, True])
def test_package_rejects_dirty_worktree(repository, tmp_path, untracked):
    root, git, _ = repository
    (root / ("new.txt" if untracked else "content.bin")).write_bytes(b"changed")
    with pytest.raises(RuntimeError, match="不干净"):
        package_plugin(root, tmp_path / "output", git)


def test_package_rejects_stale_committed_hash(repository, tmp_path):
    root, git, run = repository
    (root / "content.bin").write_bytes(b"changed")
    run("add", ".")
    run("commit", "-m", "stale hash")
    with pytest.raises(RuntimeError, match="校验失败"):
        package_plugin(root, tmp_path / "output", git)
