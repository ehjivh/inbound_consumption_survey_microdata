"""
inbound_app/backend/start.py
FastAPI バックエンド起動スクリプト（引数なし実行可能）
"""
import subprocess, sys, os
from pathlib import Path

os.chdir(Path(__file__).parent)
subprocess.run([sys.executable, "-m", "uvicorn", "main:app",
                "--host", "127.0.0.1", "--port", "8000", "--reload"])
