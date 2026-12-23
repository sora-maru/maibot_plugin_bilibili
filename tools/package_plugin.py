from __future__ import annotations

import argparse
import hashlib
import io
import json
import shutil
import subprocess
import zipfile
import zlib
from pathlib import Path


def package_plugin(root: Path, output: Path, git: str = "git") -> Path:
    def run(*args: str) -> bytes:
        return subprocess.check_output([git, "-C", str(root), *args])

    if run("status", "--porcelain", "--untracked-files=all").strip():
        raise RuntimeError("工作区不干净，请先提交全部改动")
    archive = run("archive", "--format=zip", "HEAD")
    with zipfile.ZipFile(io.BytesIO(archive)) as source:
        archive_names = set(source.namelist())
        manifest = json.loads(source.read("_manifest.json"))
        version = manifest["version"]
        expected = {name: source.read(name) for name in source.namelist() if not name.endswith("/")}
        lines = expected["CONTENTS.sha256"].decode("utf-8").splitlines()
        hashes = dict((line.split("  ", 1)[1], line.split("  ", 1)[0]) for line in lines if line.strip())
        if set(hashes) != set(expected) - {"CONTENTS.sha256"}:
            raise RuntimeError("文件清单与提交内容不一致")
        for name, digest in hashes.items():
            if hashlib.sha256(expected[name]).hexdigest() != digest:
                raise RuntimeError(f"文件校验失败：{name}")
    output.mkdir(parents=True, exist_ok=True)
    target = output / f"maibot-plugin-bilibili-{version}.zip"
    target.write_bytes(archive)
    with zipfile.ZipFile(target) as packaged:
        if packaged.testzip() is not None or set(packaged.namelist()) != archive_names:
            raise RuntimeError("压缩包校验失败")
        for name, content in expected.items():
            if packaged.read(name) != content or packaged.getinfo(name).CRC != zlib.crc32(content) & 0xFFFFFFFF:
                raise RuntimeError(f"压缩包文件校验失败：{name}")
    target.with_suffix(".zip.sha256").write_text(hashlib.sha256(archive).hexdigest() + "  " + target.name + "\n", encoding="utf-8")
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description="从干净的 Git 提交生成并校验插件压缩包")
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parents[1] / "dist")
    parser.add_argument("--git", default=shutil.which("git") or "git")
    args = parser.parse_args()
    print(package_plugin(Path(__file__).resolve().parents[1], args.output.resolve(), args.git))


if __name__ == "__main__":
    main()
