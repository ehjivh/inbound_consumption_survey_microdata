# backend.spec
# PyInstaller 設定: FastAPI バックエンドを backend_server.exe へビルドする
# 使用方法: pyinstaller backend.spec --distpath dist/backend --workpath build

import sys
from pathlib import Path

block_cipher = None

BACKEND_DIR = Path('inbound_app/backend')

a = Analysis(
    [str(BACKEND_DIR / 'main.py')],
    pathex=[str(BACKEND_DIR)],
    binaries=[],
    datas=[
        (str(BACKEND_DIR / 'segment_rules.json'), '.'),
    ],
    hiddenimports=[
        'uvicorn',
        'uvicorn.logging',
        'uvicorn.loops',
        'uvicorn.loops.auto',
        'uvicorn.protocols',
        'uvicorn.protocols.http',
        'uvicorn.protocols.http.auto',
        'uvicorn.protocols.websockets',
        'uvicorn.protocols.websockets.auto',
        'uvicorn.lifespan',
        'uvicorn.lifespan.on',
        'fastapi',
        'duckdb',
        'pyarrow',
        'pandas',
        'pydantic',
        'pydantic.deprecated.class_validators',
        'email_validator',
        'starlette',
        'anyio',
        'anyio._backends._asyncio',
        # routers
        'routers.upload',
        'routers.settings',
        'routers.analysis',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='backend_server',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
