"""Phase 7 テスト: サイドカー認証ミドルウェア・CORS制限・データフォルダ差し替え・ビルド設定確認。

個票データ・実集計値・秘密鍵は使用しない。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.ingest.registry import SOURCE_CREDIT
from app.main import TAURI_ALLOWED_ORIGINS, create_app
import build_sidecar
import sidecar_main

PROJECT_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# 1. トークン未設定時（開発用・従来どおり）
# ---------------------------------------------------------------------------

def test_no_token_env_allows_api_requests(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("INBOUND_API_TOKEN", raising=False)
    monkeypatch.setenv("INBOUND_DATA_DIR", str(tmp_path / "dev_data"))

    app = create_app()
    client = TestClient(app)

    for path in ("/", "/api/system/status", "/api/settings", "/api/ingest/datasets", "/api/regions"):
        res = client.get(path)
        assert res.status_code == 200, f"{path} failed: {res.status_code} {res.text}"
        assert res.json().get("source_credit") == SOURCE_CREDIT

    # 未設定時は従来どおり CORS が任意のオリジンを許可する
    cors_res = client.get("/api/system/status", headers={"Origin": "http://example.local:3000"})
    assert cors_res.status_code == 200
    assert cors_res.headers.get("access-control-allow-origin") in ("*", "http://example.local:3000")


def test_blank_token_env_behaves_like_unset(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("INBOUND_API_TOKEN", "   ")
    monkeypatch.setenv("INBOUND_DATA_DIR", str(tmp_path / "blank_token_data"))

    client = TestClient(create_app())
    assert client.get("/api/system/status").status_code == 200


# ---------------------------------------------------------------------------
# 2. トークン設定時（401拒否・X-API-Token / Bearer 許可・CORS制限）
# ---------------------------------------------------------------------------

def test_token_auth_rejects_missing_and_wrong_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secret = "phase7-test-token-9f8e7d6c"
    monkeypatch.setenv("INBOUND_API_TOKEN", secret)
    monkeypatch.setenv("INBOUND_DATA_DIR", str(tmp_path / "auth_data"))

    client = TestClient(create_app())

    # ルート（/）はヘルス確認用として通る
    root_res = client.get("/")
    assert root_res.status_code == 200
    assert root_res.json().get("source_credit") == SOURCE_CREDIT

    # /api/ はトークンなしで 401
    for path in ("/api/system/status", "/api/settings", "/api/ingest/datasets", "/api/regions"):
        res = client.get(path)
        assert res.status_code == 401, f"{path} should require token"
        body = res.json()
        assert body.get("source_credit") == SOURCE_CREDIT
        assert "detail" in body

    # 不正な X-API-Token は 401
    res_bad_header = client.get("/api/system/status", headers={"X-API-Token": "wrong-token"})
    assert res_bad_header.status_code == 401

    # 不正な Authorization: Bearer は 401
    res_bad_bearer = client.get(
        "/api/system/status", headers={"Authorization": "Bearer wrong-token"}
    )
    assert res_bad_bearer.status_code == 401

    # 正しい X-API-Token で通る
    res_ok_header = client.get("/api/system/status", headers={"X-API-Token": secret})
    assert res_ok_header.status_code == 200
    assert res_ok_header.json().get("source_credit") == SOURCE_CREDIT

    # 正しい Authorization: Bearer でも通る
    res_ok_bearer = client.get(
        "/api/settings", headers={"Authorization": f"Bearer {secret}"}
    )
    assert res_ok_bearer.status_code == 200
    assert res_ok_bearer.json().get("source_credit") == SOURCE_CREDIT

    # 小文字 bearer プレフィックスも許容する
    res_ok_lower = client.get(
        "/api/regions", headers={"Authorization": f"bearer {secret}"}
    )
    assert res_ok_lower.status_code == 200


def test_token_mode_restricts_cors_origins(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secret = "phase7-cors-token-12345"
    monkeypatch.setenv("INBOUND_API_TOKEN", secret)
    monkeypatch.setenv("INBOUND_DATA_DIR", str(tmp_path / "cors_data"))

    client = TestClient(create_app())

    # Tauri 許可オリジンのプリフライト OPTIONS はトークンなしで通り ACAO が付く
    for allowed_origin in TAURI_ALLOWED_ORIGINS:
        pre = client.options(
            "/api/system/status",
            headers={
                "Origin": allowed_origin,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "X-API-Token",
            },
        )
        assert pre.status_code == 200
        assert pre.headers.get("access-control-allow-origin") == allowed_origin

    # 許可オリジンからの 401 応答にも CORS ヘッダが付く
    unauth = client.get("/api/system/status", headers={"Origin": "tauri://localhost"})
    assert unauth.status_code == 401
    assert unauth.headers.get("access-control-allow-origin") == "tauri://localhost"

    # 未許可オリジンは拒否される（Access-Control-Allow-Origin が付かない）
    evil_origin = "https://evil.example.com"
    pre_evil = client.options(
        "/api/system/status",
        headers={
            "Origin": evil_origin,
            "Access-Control-Request-Method": "GET",
        },
    )
    assert pre_evil.headers.get("access-control-allow-origin") is None

    req_evil = client.get(
        "/api/system/status",
        headers={"Origin": evil_origin, "X-API-Token": secret},
    )
    assert req_evil.status_code == 200
    assert req_evil.headers.get("access-control-allow-origin") is None


# ---------------------------------------------------------------------------
# 3. データフォルダ差し替え（INBOUND_DATA_DIR）
# ---------------------------------------------------------------------------

def test_data_dir_override_via_env_and_persistence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    custom_dir = tmp_path / "user_app_data" / "data_local"
    monkeypatch.setenv("INBOUND_DATA_DIR", str(custom_dir))
    monkeypatch.setenv("INBOUND_API_TOKEN", "dir-test-token")

    app = create_app()
    assert app.state.registry.root == custom_dir
    assert app.state.region_store.root == custom_dir
    assert app.state.settings_store.root == custom_dir
    assert custom_dir.is_dir()

    client = TestClient(app)
    headers = {"X-API-Token": "dir-test-token"}

    # 設定の永続化が差し替え先フォルダへ書き込まれること
    put_res = client.put(
        "/api/settings",
        json={"small_n_threshold": 45, "small_n_mode": "suppress"},
        headers=headers,
    )
    assert put_res.status_code == 200
    settings_file = custom_dir / "settings.json"
    assert settings_file.is_file()
    saved = json.loads(settings_file.read_text(encoding="utf-8"))
    assert saved["small_n_threshold"] == 45
    assert saved["small_n_mode"] == "suppress"

    # 地域定義の永続化も差し替え先フォルダへ書き込まれること
    reg_res = client.post(
        "/api/regions",
        json={"name": "テスト地域", "prefecture_nos": [27]},
        headers=headers,
    )
    assert reg_res.status_code == 201
    regions_file = custom_dir / "regions.json"
    assert regions_file.is_file()


def test_data_dir_defaults_to_project_data_local(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("INBOUND_DATA_DIR", raising=False)
    monkeypatch.delenv("INBOUND_API_TOKEN", raising=False)

    app = create_app()
    expected = PROJECT_ROOT / "data_local"
    assert app.state.registry.root == expected
    assert app.state.region_store.root == expected
    assert app.state.settings_store.root == expected


# ---------------------------------------------------------------------------
# 4. sidecar_main.py / build_sidecar.py / Tauri 設定の構造検証
# ---------------------------------------------------------------------------

def test_sidecar_main_args_and_loopback_guard(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("INBOUND_API_TOKEN", raising=False)
    monkeypatch.delenv("INBOUND_DATA_DIR", raising=False)

    target_dir = tmp_path / "sidecar_data"
    args = sidecar_main.parse_args(
        ["--host", "127.0.0.1", "--port", "18432", "--token", "abc123", "--data-dir", str(target_dir)]
    )
    host, port, token, data_dir = sidecar_main.configure_environment(args)
    assert host == "127.0.0.1"
    assert port == 18432
    assert token == "abc123"
    assert data_dir == str(target_dir)

    # 非ループバック（0.0.0.0等）は個票保護のため拒否される
    bad_args = sidecar_main.parse_args(["--host", "0.0.0.0", "--port", "18432"])
    with pytest.raises(ValueError):
        sidecar_main.configure_environment(bad_args)


def test_build_sidecar_triple_detection_and_staging(tmp_path: Path) -> None:
    assert build_sidecar.detect_target_triple("Windows", "AMD64", use_rustc=False) == "x86_64-pc-windows-msvc"
    assert build_sidecar.detect_target_triple("Darwin", "arm64", use_rustc=False) == "aarch64-apple-darwin"
    assert build_sidecar.detect_target_triple("Darwin", "x86_64", use_rustc=False) == "x86_64-apple-darwin"
    assert build_sidecar.detect_target_triple("Linux", "x86_64", use_rustc=False) == "x86_64-unknown-linux-gnu"

    # Windows onedir 配置検証
    win_dist = tmp_path / "dist_win"
    (win_dist / "_internal").mkdir(parents=True)
    (win_dist / "inbound-sidecar.exe").write_bytes(b"MZ-dummy")
    (win_dist / "_internal" / "python312.dll").write_bytes(b"dll")
    win_bins = tmp_path / "bins_win"
    win_bin, win_internal = build_sidecar.stage_onedir_output(
        win_dist, win_bins, "x86_64-pc-windows-msvc"
    )
    assert win_bin == win_bins / "inbound-sidecar-x86_64-pc-windows-msvc.exe"
    assert win_bin.is_file()
    assert (win_internal / "python312.dll").is_file()

    # macOS onedir 配置検証（ラッパー + _internal/inbound-sidecar-bin + _internal/_internal）
    mac_dist = tmp_path / "dist_mac"
    (mac_dist / "_internal").mkdir(parents=True)
    (mac_dist / "inbound-sidecar").write_bytes(b"mach-o-dummy")
    (mac_dist / "_internal" / "libpython.dylib").write_bytes(b"dylib")
    mac_bins = tmp_path / "bins_mac"
    mac_bin, mac_internal = build_sidecar.stage_onedir_output(
        mac_dist, mac_bins, "aarch64-apple-darwin"
    )
    assert mac_bin == mac_bins / "inbound-sidecar-aarch64-apple-darwin"
    assert mac_bin.is_file()
    assert "Resources/_internal/inbound-sidecar-bin" in mac_bin.read_text(encoding="utf-8")
    assert (mac_internal / "inbound-sidecar-bin").is_file()
    assert (mac_internal / "_internal" / "libpython.dylib").is_file()


def test_tauri_config_and_capabilities_constraints() -> None:
    tauri_conf = json.loads(
        (PROJECT_ROOT / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8")
    )
    assert tauri_conf["build"]["frontendDist"] == "../frontend/dist"
    assert tauri_conf["build"]["devUrl"] == "http://localhost:5173"
    assert set(tauri_conf["bundle"]["targets"]) == {"nsis", "msi", "dmg", "app"}
    assert tauri_conf["bundle"]["windows"]["webviewInstallMode"]["type"] == "downloadBootstrapper"
    assert "binaries/inbound-sidecar" in tauri_conf["bundle"]["externalBin"]
    updater = tauri_conf["plugins"]["updater"]
    assert any("latest.json" in ep for ep in updater["endpoints"])
    assert updater["pubkey"] == "REPLACE_WITH_TAURI_UPDATER_PUBLIC_KEY"

    caps = json.loads(
        (PROJECT_ROOT / "src-tauri" / "capabilities" / "default.json").read_text(encoding="utf-8")
    )
    perms = caps["permissions"]
    assert "core:default" in perms
    shell_perms = [p for p in perms if isinstance(p, dict) and str(p.get("identifier", "")).startswith("shell:")]
    assert len(shell_perms) == 1
    assert shell_perms[0]["allow"][0]["name"] == "binaries/inbound-sidecar"
    assert shell_perms[0]["allow"][0]["sidecar"] is True
