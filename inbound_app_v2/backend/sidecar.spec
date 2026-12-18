# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for inbound-sidecar (onedir mode).

仕様書第9.1節の方針に従い、起動時の展開遅延とウイルス対策ソフトの誤検知を避けるため
onefile ではなく onedir 形式でビルドする。UPX圧縮は無効化する。
"""
from __future__ import annotations

from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
)

SPEC_DIR = Path(SPECPATH).resolve()
PROJECT_ROOT = SPEC_DIR.parent
METADATA_DIR = PROJECT_ROOT / "metadata"

hiddenimports = [
    # Uvicorn dynamic imports
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.http.httptools_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    # FastAPI / Starlette / AnyIO / Pydantic
    "anyio._backends._asyncio",
    "multipart",
    "python_multipart",
    "orjson",
    "pydantic",
    "pydantic_core",
    # Excel / Polars
    "openpyxl",
    "openpyxl.cell._writer",
    "et_xmlfile",
    "polars",
]
hiddenimports += collect_submodules("app")

datas = [
    (str(METADATA_DIR), "metadata"),
]
datas += collect_data_files("polars")

binaries = []
binaries += collect_dynamic_libs("polars")

a = Analysis(
    ["sidecar_main.py"],
    pathex=[str(SPEC_DIR)],
    binaries=binaries,
    datas=datas,
    hiddenimports=sorted(set(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "matplotlib",
        "scipy",
        "pandas",
        "pytest",
        "IPython",
        "jupyter",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="inbound-sidecar",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="inbound-sidecar",
)
