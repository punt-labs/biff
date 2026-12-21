"""Build a versioned OpenCode ZIP and pin those bytes in the release CLI."""

from __future__ import annotations

import json
import re
import sys
from hashlib import file_digest, sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


def build(root: Path, version: str) -> Path:
    """Archive the plugin and its locked production dependencies in stable order."""
    source = root / "plugins/opencode"
    manifest = json.loads((source / "package.json").read_text())
    if (
        not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][\w.-]+)?", version)
        or manifest["version"] != version
        or manifest["name"] != "@punt-labs/biff-opencode"
    ):
        msg = "OpenCode package name or version does not match the release tag"
        raise ValueError(msg)
    if not (source / "node_modules/ws/index.js").is_file():
        msg = "Install the locked production dependencies before packaging"
        raise ValueError(msg)
    target = root / ".tmp" / f"biff-opencode-{version}.zip"
    target.parent.mkdir(exist_ok=True)
    files = [source / "LICENSE", source / "package.json"]
    for folder in (source / "src", source / "node_modules"):
        files.extend(sorted(folder.rglob("*")))
    tree = sha256()
    with ZipFile(target, "w") as archive:
        for path in sorted(files):
            if path.is_symlink():
                msg = f"Unexpected link in OpenCode release: {path}"
                raise ValueError(msg)
            if path.is_dir() or path.name == ".package-lock.json":
                continue
            info = ZipInfo(path.relative_to(source).as_posix())
            data = path.read_bytes()
            tree.update(info.filename.encode() + b"\0" + sha256(data).digest())
            archive.writestr(info, data, compress_type=ZIP_DEFLATED)
    with target.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    pin = root / "packages/punt-biff-cli/src/biff/cli/opencode.json"
    manifest = {"version": version, "sha256": digest, "tree": tree.hexdigest()}
    pin.write_text(json.dumps(manifest) + "\n")
    return target


if __name__ == "__main__":
    build(Path(__file__).resolve().parents[1], sys.argv[1])
