#!/usr/bin/env python3
"""Build a self-contained portable Linux release archive (.tar.zst) for HCL Linux."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from hcl_linux.app_icon import ensure_app_icons
from hcl_linux.assets import _assets_complete
from hcl_linux.config import AssetPaths


def read_project_version(pyproject_path: Path) -> str:
    """Parse project version string from pyproject.toml."""
    txt = pyproject_path.read_text(encoding="utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', txt, flags=re.MULTILINE)
    return m.group(1) if m else "0.1.0"


def _ignore_pycache(_dir: str, entries: list[str]) -> set[str]:
    return {e for e in entries if e == "__pycache__" or e.endswith((".pyc", ".pyo", ".tmp"))}


def stage_release_tree(
    paths: AssetPaths,
    stage_dir: Path,
    include_assets: bool = True,
) -> Path:
    """Stage clean release tree inside `stage_dir` and return its root Path."""
    if include_assets and not _assets_complete(paths):
        raise RuntimeError(
            f"Complete assets not found under {paths.assets_dir}. Run `./hcl init-assets` first or pass --lite."
        )
    ensure_app_icons(paths)

    stage_dir.mkdir(parents=True, exist_ok=True)
    for rel_file in ("hcl", "pyproject.toml", "README.md", "install.sh", "uninstall.sh"):
        src = paths.workspace / rel_file
        if src.exists():
            dst = stage_dir / rel_file
            shutil.copy2(src, dst)
            if rel_file in ("hcl", "install.sh", "uninstall.sh"):
                dst.chmod(0o755)

    for rel_dir in ("hcl_linux", "tests"):
        src_d = paths.workspace / rel_dir
        if src_d.exists():
            shutil.copytree(src_d, stage_dir / rel_dir, ignore=_ignore_pycache)

    (stage_dir / "projects").mkdir(exist_ok=True)

    dst_assets = stage_dir / "assets"
    dst_assets.mkdir(exist_ok=True)
    if include_assets:
        for sub in ("images", "kernels", "devicecfgs", "icons", "meta"):
            src_sub = paths.assets_dir / sub
            if src_sub.exists():
                def _meta_ignore(d: str, entries: list[str]) -> set[str]:
                    bad = _ignore_pycache(d, entries)
                    if Path(d).name == "meta":
                        bad.add("prefs.json")
                    return bad
                shutil.copytree(src_sub, dst_assets / sub, ignore=_meta_ignore)
    else:
        if paths.icons_dir.exists():
            shutil.copytree(paths.icons_dir, dst_assets / "icons", ignore=_ignore_pycache)

    return stage_dir


def build_archive(
    paths: AssetPaths,
    out_dir: Path,
    version: str | None = None,
    include_assets: bool = True,
    zstd_level: int = 3,
) -> tuple[Path, Path]:
    """Build `.tar.zst` archive + `.sha256` checksum file inside `out_dir`."""
    ver = version or read_project_version(paths.workspace / "pyproject.toml")
    flavor = "linux-x86_64" if include_assets else "lite-src"
    pkg_name = f"hcl-linux-{ver}-{flavor}"
    out_dir.mkdir(parents=True, exist_ok=True)
    archive_path = out_dir / f"{pkg_name}.tar.zst"
    sha_path = out_dir / f"{pkg_name}.tar.zst.sha256"

    tmp_archive = archive_path.with_suffix(".tar.zst.tmp")
    tmp_archive.unlink(missing_ok=True)

    with tempfile.TemporaryDirectory(prefix="hcl_pkg_stage_") as td:
        stage_dir = Path(td) / pkg_name
        stage_release_tree(paths, stage_dir, include_assets=include_assets)

        tar_proc = subprocess.Popen(
            ["tar", "--sort=name", "--owner=0", "--group=0", "--numeric-owner", "-C", td, "-cf", "-", pkg_name],
            stdout=subprocess.PIPE,
        )
        assert tar_proc.stdout is not None
        zstd_proc = subprocess.run(
            ["zstd", "-T0", f"-{zstd_level}", "-q", "-o", str(tmp_archive)],
            stdin=tar_proc.stdout,
            check=False,
        )
        tar_proc.stdout.close()
        tar_rc = tar_proc.wait()
        if tar_rc != 0 or zstd_proc.returncode != 0:
            tmp_archive.unlink(missing_ok=True)
            raise RuntimeError(f"Archive build failed (tar={tar_rc}, zstd={zstd_proc.returncode})")

    tmp_archive.replace(archive_path)

    digest = hashlib.sha256()
    with archive_path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
    sha_line = f"{digest.hexdigest()}  {archive_path.name}\n"
    sha_path.write_text(sha_line, encoding="utf-8")
    return archive_path, sha_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Package HCL Linux into a portable .tar.zst bundle")
    parser.add_argument("--out-dir", default=str(ROOT_DIR / "dist"), help="Output directory (default: ./dist)")
    parser.add_argument("--lite", action="store_true", help="Exclude QEMU disk images & kernels (~small bundle)")
    parser.add_argument("--level", type=int, default=3, help="zstd compression level (1..19, default: 3)")
    parser.add_argument("--version", help="Override release version string")
    args = parser.parse_args(argv)

    paths = AssetPaths.from_workspace(ROOT_DIR)
    archive, sha = build_archive(
        paths,
        out_dir=Path(args.out_dir).resolve(),
        version=args.version,
        include_assets=not args.lite,
        zstd_level=args.level,
    )
    size_mb = archive.stat().st_size / (1024 * 1024)
    print(f"Built archive: {archive} ({size_mb:.1f} MiB)")
    print(f"Checksum:      {sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
