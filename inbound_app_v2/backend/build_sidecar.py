"""PyInstaller (onedir) で Python サイドカーをビルドし、src-tauri/binaries/ へ配置するスクリプト。

OS・アーキテクチャごとの Rust/Tauri target triple 付き名称で配置する。
- Windows:
    src-tauri/binaries/inbound-sidecar-<triple>.exe
    src-tauri/binaries/_internal/...
- macOS / Linux:
    src-tauri/binaries/inbound-sidecar-<triple>        (POSIX exec ラッパー)
    src-tauri/binaries/_internal/inbound-sidecar-bin   (PyInstaller onedir 実行体)
    src-tauri/binaries/_internal/_internal/...         (同梱ライブラリ・metadata)

macOS の .app バンドルでは externalBin が Contents/MacOS/、resources が
Contents/Resources/ へ配置されるため、ラッパーから相対パスで Resources/_internal を
起動することで Windows/macOS 双方の Tauri バンドルおよび開発実行を統一的に扱う。
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import stat
import subprocess
import sys
from pathlib import Path

SIDECAR_NAME = "inbound-sidecar"

TARGET_TRIPLE_MAP: dict[tuple[str, str], str] = {
    ("windows", "amd64"): "x86_64-pc-windows-msvc",
    ("windows", "x86_64"): "x86_64-pc-windows-msvc",
    ("windows", "arm64"): "aarch64-pc-windows-msvc",
    ("windows", "aarch64"): "aarch64-pc-windows-msvc",
    ("darwin", "arm64"): "aarch64-apple-darwin",
    ("darwin", "aarch64"): "aarch64-apple-darwin",
    ("darwin", "x86_64"): "x86_64-apple-darwin",
    ("linux", "x86_64"): "x86_64-unknown-linux-gnu",
    ("linux", "amd64"): "x86_64-unknown-linux-gnu",
    ("linux", "aarch64"): "aarch64-unknown-linux-gnu",
    ("linux", "arm64"): "aarch64-unknown-linux-gnu",
}

UNIX_WRAPPER_TEMPLATE = """#!/bin/sh
set -eu
DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
if [ -x "$DIR/../Resources/_internal/inbound-sidecar-bin" ]; then
  exec "$DIR/../Resources/_internal/inbound-sidecar-bin" "$@"
elif [ -x "$DIR/_internal/inbound-sidecar-bin" ]; then
  exec "$DIR/_internal/inbound-sidecar-bin" "$@"
else
  echo "inbound-sidecar runtime binary not found next to $0" >&2
  exit 1
fi
"""


def detect_target_triple(
    system: str | None = None,
    machine: str | None = None,
    *,
    use_rustc: bool = True,
) -> str:
    """OS・アーキテクチャから Tauri 用の target triple を判定する。"""
    if system is None and machine is None and use_rustc:
        rustc = shutil.which("rustc")
        if rustc:
            try:
                out = subprocess.check_output([rustc, "-vV"], text=True, stderr=subprocess.DEVNULL)
                for line in out.splitlines():
                    if line.startswith("host:"):
                        triple = line.split(":", 1)[1].strip()
                        if triple:
                            return triple
            except (OSError, subprocess.SubprocessError):
                pass

    sys_key = (system or platform.system()).strip().lower()
    mach_key = (machine or platform.machine()).strip().lower()
    triple = TARGET_TRIPLE_MAP.get((sys_key, mach_key))
    if not triple:
        raise RuntimeError(
            f"未対応のOS/アーキテクチャです: system={sys_key!r}, machine={mach_key!r}。"
            "--target-triple で明示指定してください。"
        )
    return triple


def is_windows_triple(triple: str) -> bool:
    return "windows" in triple.lower()


def _chmod_exec(path: Path) -> None:
    mode = path.stat().st_mode
    path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def stage_onedir_output(
    dist_dir: Path,
    binaries_dir: Path,
    target_triple: str,
) -> tuple[Path, Path]:
    """PyInstaller onedir 出力を src-tauri/binaries/ 配下へ配置する。"""
    windows = is_windows_triple(target_triple)
    exe_ext = ".exe" if windows else ""
    built_exe = dist_dir / f"{SIDECAR_NAME}{exe_ext}"
    built_internal = dist_dir / "_internal"

    if not built_exe.is_file():
        raise FileNotFoundError(f"PyInstaller 実行体が見つかりません: {built_exe}")
    if not built_internal.is_dir():
        raise FileNotFoundError(f"PyInstaller _internal ディレクトリが見つかりません: {built_internal}")

    binaries_dir.mkdir(parents=True, exist_ok=True)
    target_bin = binaries_dir / f"{SIDECAR_NAME}-{target_triple}{exe_ext}"
    target_internal = binaries_dir / "_internal"

    if target_internal.exists():
        shutil.rmtree(target_internal)
    if target_bin.exists():
        target_bin.unlink()

    if windows:
        shutil.copy2(built_exe, target_bin)
        shutil.copytree(built_internal, target_internal)
    else:
        target_internal.mkdir(parents=True, exist_ok=True)
        runtime_bin = target_internal / f"{SIDECAR_NAME}-bin"
        shutil.copy2(built_exe, runtime_bin)
        _chmod_exec(runtime_bin)
        shutil.copytree(built_internal, target_internal / "_internal")
        target_bin.write_text(UNIX_WRAPPER_TEMPLATE, encoding="utf-8", newline="\n")
        _chmod_exec(target_bin)

    return target_bin, target_internal


def build_sidecar(
    backend_dir: Path,
    binaries_dir: Path,
    target_triple: str,
    *,
    skip_pyinstaller: bool = False,
) -> tuple[Path, Path]:
    spec_path = backend_dir / "sidecar.spec"
    if not spec_path.is_file():
        raise FileNotFoundError(f"spec ファイルが見つかりません: {spec_path}")

    if not skip_pyinstaller:
        cmd = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--clean",
            "--noconfirm",
            str(spec_path),
        ]
        subprocess.run(cmd, cwd=str(backend_dir), check=True)

    dist_dir = backend_dir / "dist" / SIDECAR_NAME
    return stage_onedir_output(dist_dir, binaries_dir, target_triple)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Python サイドカーを PyInstaller (onedir) でビルドして src-tauri/binaries/ へ配置する"
    )
    parser.add_argument(
        "--target-triple",
        default=None,
        help="Rust/Tauri target triple（例: x86_64-pc-windows-msvc, aarch64-apple-darwin）",
    )
    parser.add_argument(
        "--detect-triple",
        action="store_true",
        help="判定された target triple を出力して終了する",
    )
    parser.add_argument(
        "--skip-pyinstaller",
        action="store_true",
        help="PyInstaller 実行を省略し、既存の backend/dist/inbound-sidecar のみ配置する",
    )
    args = parser.parse_args(argv)

    triple = args.target_triple or detect_target_triple()
    if args.detect_triple:
        print(triple)
        return 0

    backend_dir = Path(__file__).resolve().parent
    project_root = backend_dir.parent
    binaries_dir = project_root / "src-tauri" / "binaries"

    target_bin, target_internal = build_sidecar(
        backend_dir=backend_dir,
        binaries_dir=binaries_dir,
        target_triple=triple,
        skip_pyinstaller=args.skip_pyinstaller,
    )
    print(f"Sidecar staged for {triple}:")
    print(f"  binary:   {target_bin}")
    print(f"  internal: {target_internal}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
