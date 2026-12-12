"""验证主工程上传的 GitHub Actions 静态制品并安全解包。"""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import tarfile
import tempfile
import zipfile


ROOT_FILES = {
    ".nojekyll", "CNAME", "index.html", "release.json", "VERSION",
    "LICENSE", "MOD-LICENSE", "NOTICE.md",
}
ASSET_DIRS = {"src", "modules", "public"}
PRIVATE_SUFFIXES = {".pem", ".key", ".jks", ".keystore", ".p12", ".pfx", ".log", ".apk"}
MAX_BYTES = 250 * 1024**2


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def unpack(archive, output, expected_digest, sha, version, run_id, attempt):
    if output.exists() or output.is_symlink():
        raise ValueError("站点目录必须尚未存在")
    if archive.stat().st_size > MAX_BYTES or f"sha256:{digest(archive)}" != expected_digest:
        raise ValueError("制品下载摘要或大小不符")

    output = output.resolve()
    with tempfile.TemporaryDirectory(prefix="oreki-pages-", dir=output.parent) as temporary:
        stage = Path(temporary) / "site"
        stage.mkdir()
        payload = Path(temporary) / "site.tar.gz"
        with zipfile.ZipFile(archive) as package:
            entries = package.infolist()
            if len(entries) != 1 or entries[0].filename != "oreki-site.tar.gz" or entries[0].file_size > MAX_BYTES:
                raise ValueError("静态制品 ZIP 内容与约定不符")
            with package.open(entries[0]) as source, payload.open("wb") as target:
                shutil.copyfileobj(source, target)

        total = 0
        names = set()
        with tarfile.open(payload) as site:
            for entry in site:
                name = PurePosixPath(entry.name)
                if name == PurePosixPath(".") and entry.isdir():
                    continue
                top = name.parts[0]
                allowed = (top in ROOT_FILES and len(name.parts) == 1 and entry.isfile()) or top in ASSET_DIRS
                if (not allowed or name.is_absolute() or "\\" in entry.name or ".." in name.parts
                        or name in names or not (entry.isfile() or entry.isdir())
                        or any(part.startswith(".") and part != ".nojekyll" for part in name.parts)
                        or name.suffix.lower() in PRIVATE_SUFFIXES):
                    raise ValueError(f"制品路径与类型不符：{entry.name}")
                total += entry.size
                if total > MAX_BYTES or len(names) >= 20_000:
                    raise ValueError("静态制品解包超出容量限制")
                site.extract(entry, stage, filter="data")
                names.add(name)

        for required in (*ROOT_FILES, "src/main.js", "public/icon.png", "public/oreki-core.wasm"):
            if not (stage / required).is_file():
                raise ValueError(f"制品缺少文件：{required}")
        manifest = json.loads((stage / "release.json").read_bytes())
        if manifest != {
            "source_sha": sha, "version": version, "build_run_id": run_id,
            "build_run_attempt": attempt, "wasm_sha256": digest(stage / "public/oreki-core.wasm"),
        }:
            raise ValueError("制品来源、版本、运行标识或 WASM 摘要不符")
        if (stage / "CNAME").read_bytes() != b"oreki.net\n" or (
            stage / "VERSION"
        ).read_text(encoding="ascii").strip() != version:
            raise ValueError("制品域名或版本文件不符")
        stage.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    for argument in ("expected_digest", "sha", "version", "run_id", "attempt"):
        parser.add_argument(argument)
    unpack(**vars(parser.parse_args()))
