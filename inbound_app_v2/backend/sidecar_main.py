"""Tauri サイドカー起動用エントリーポイント（127.0.0.1 専用）。

引数または環境変数でポート・APIトークン・データフォルダを受け取り、
FastAPI アプリをローカルループバック（127.0.0.1）のみで起動する。
"""
from __future__ import annotations

import argparse
import multiprocessing
import os
import sys
from pathlib import Path

import uvicorn

ALLOWED_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    default_port = int(os.environ.get("INBOUND_API_PORT", "8000"))
    parser = argparse.ArgumentParser(
        description="インバウンド消費動向調査 個票分析アプリ バックエンドサイドカー"
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="バインドホスト（ローカルループバック 127.0.0.1 のみ許可）",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=default_port,
        help="待受ポート番号（既定: INBOUND_API_PORT または 8000）",
    )
    parser.add_argument(
        "--token",
        default=None,
        help="API認証トークン（未指定時は環境変数 INBOUND_API_TOKEN を使用）",
    )
    parser.add_argument(
        "--data-dir",
        default=None,
        help="データ保存フォルダ（未指定時は環境変数 INBOUND_DATA_DIR または data_local）",
    )
    parser.add_argument(
        "--log-level",
        default=os.environ.get("INBOUND_LOG_LEVEL", "info"),
        help="uvicorn ログレベル（既定: info）",
    )
    return parser.parse_args(argv)


def validate_host(host: str) -> str:
    normalized = host.strip()
    if normalized not in ALLOWED_LOOPBACK_HOSTS:
        raise ValueError(
            f"個票データ保護のため外部公開ホスト（{normalized}）は禁止されています。"
            "127.0.0.1 を指定してください。"
        )
    return normalized


def configure_environment(args: argparse.Namespace) -> tuple[str, int, str | None, str | None]:
    host = validate_host(args.host)
    if not (1 <= args.port <= 65535):
        raise ValueError(f"ポート番号が範囲外です: {args.port}")

    token = args.token if args.token is not None else os.environ.get("INBOUND_API_TOKEN")
    if token is not None:
        token = token.strip()
        if token:
            os.environ["INBOUND_API_TOKEN"] = token
        else:
            token = None

    data_dir = args.data_dir if args.data_dir is not None else os.environ.get("INBOUND_DATA_DIR")
    if data_dir is not None:
        data_dir = str(Path(data_dir).expanduser())
        if data_dir.strip():
            os.environ["INBOUND_DATA_DIR"] = data_dir
        else:
            data_dir = None

    return host, args.port, token, data_dir


def main(argv: list[str] | None = None) -> int:
    multiprocessing.freeze_support()
    # Ensure backend directory is importable when invoked as a script.
    backend_dir = Path(__file__).resolve().parent
    if str(backend_dir) not in sys.path:
        sys.path.insert(0, str(backend_dir))

    args = parse_args(argv)
    host, port, token, data_dir = configure_environment(args)

    from app.main import create_app

    app = create_app(api_token=token, data_dir=data_dir)
    uvicorn.run(
        app,
        host=host,
        port=port,
        log_level=args.log_level,
        access_log=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
