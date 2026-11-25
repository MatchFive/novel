"""配置 API（2026-11-25 用户拍板）：web 前端模型配置的读写后端。

- GET /api/config：读全局配置（**api_key 明文回显**——127.0.0.1 单用户本地应用，
  用户拍板）；含 providers / tier_provider / default_provider / default_tier / web_verify。
- PUT /api/config：整表写回全局 config.toml——**未知顶键与段（library_root/[search]/
  用户自定义）原样保留**；写后热重载（app.state.settings 换新 + 会话/缓存清空，
  下一次请求按新配置重建）。在飞 run 用旧配置跑到结束（docstring 注明）。
- 校验失败 400 且**不动文件**；未传 config_path（测试/嵌入）→ 409。
"""
from fastapi.testclient import TestClient

from harness.config import Settings, load_settings
from harness.web.app import create_app


def _make_client(tmp_path, toml_text=None):
    from harness.web.app import create_app

    novels = tmp_path / "novels"
    novels.mkdir(parents=True, exist_ok=True)
    cfg = tmp_path / "config.toml"
    cfg.write_text(toml_text if toml_text is not None else (
        f'library_root = "{novels.as_posix()}"\n'
        'default_provider = "a"\n'
        'default_tier = "standard"\n'
        'web_verify = true\n'
        'tier_provider = { pro = "b" }\n'
        '[providers.a]\nbase_url = "https://a"\napi_key = "ka"\n'
        'lite = "a-lite"\nstandard = "a-std"\npro = "a-pro"\n'
        '[providers.b]\nbase_url = "https://b"\napi_key = "kb"\n'
        'lite = "b-lite"\nstandard = "b-std"\npro = "b-pro"\n'
    ), encoding="utf-8")
    settings = load_settings(global_path=cfg)
    return TestClient(create_app(settings, config_path=cfg)), cfg, novels


def test_get_config_returns_providers_tiers_apikey_plain(tmp_path):
    """GET：providers 全字段（api_key 明文回显，用户拍板）+ tier_provider + 档位。"""
    client, _cfg, _novels = _make_client(tmp_path)
    resp = client.get("/api/config")
    assert resp.status_code == 200
    body = resp.json()
    assert body["providers"]["a"]["api_key"] == "ka"
    assert body["providers"]["b"]["pro"] == "b-pro"
    assert body["tier_provider"] == {"pro": "b"}
    assert body["default_provider"] == "a" and body["default_tier"] == "standard"
    assert body["web_verify"] is True


def test_put_roundtrip_and_preserves_unknown_sections(tmp_path):
    """PUT：新配置生效（GET 反映、落盘），未知顶键/段原样保留（library_root/[search]）。"""
    novels = tmp_path / "novels"
    novels.mkdir(parents=True, exist_ok=True)
    client, cfg, novels = _make_client(tmp_path, toml_text=(
        f'library_root = "{novels.as_posix()}"\n'
        'custom_keep = "别丢我"\n'
        'default_provider = "a"\n'
        '[providers.a]\nbase_url = "https://a"\napi_key = "ka"\n'
        'lite = "a-lite"\nstandard = "a-std"\npro = "a-pro"\n'
        '[search]\nprovider = "x"\nbase_url = "https://s"\napi_key = "sk"\n'
        'limit = 3\ntimeout_seconds = 20\nfollowup_rounds = 0\n'
    ))
    body = {
        "providers": {"deepseek": {
            "base_url": "https://api.deepseek.test", "api_key": "kd",
            "lite": "ds-lite", "standard": "ds-std", "pro": "ds-pro"}},
        "default_provider": "deepseek",
        "default_tier": "pro",
        "web_verify": False,
        "tier_provider": {"standard": "deepseek"},
    }
    resp = client.put("/api/config", json=body)
    assert resp.status_code == 200
    got = client.get("/api/config").json()
    assert got["providers"]["deepseek"]["standard"] == "ds-std"
    assert got["default_tier"] == "pro" and got["web_verify"] is False

    import tomllib
    from pathlib import Path

    with cfg.open("rb") as f:
        disk = tomllib.load(f)
    assert Path(disk["library_root"]) == novels           # 未知顶键保留（路径分隔符不等价）
    assert disk["custom_keep"] == "别丢我"
    assert disk["search"]["api_key"] == "sk"            # [search] 段保留
    assert "deepseek" in disk["providers"] and "a" not in disk["providers"]


def test_put_invalid_400_and_file_untouched(tmp_path):
    """校验失败 400 且**不动文件**：档位映射到不存在的 provider / 缺字段。"""
    client, cfg, _novels = _make_client(tmp_path)
    before = cfg.read_text(encoding="utf-8")
    bad_tier = {
        "providers": {"a": {"base_url": "https://a", "api_key": "k",
                            "lite": "l", "standard": "s", "pro": "p"}},
        "default_provider": "a",
        "tier_provider": {"pro": "ghost"},
    }
    resp = client.put("/api/config", json=bad_tier)
    assert resp.status_code == 400 and "pro" in resp.json()["error"]
    missing_field = {
        "providers": {"a": {"base_url": "https://a", "api_key": "k",
                            "lite": "l", "standard": "s"}},
        "default_provider": "a",
    }
    resp = client.put("/api/config", json=missing_field)
    assert resp.status_code == 422                    # schema 缺字段 = pydantic 422（同样不动文件）
    assert cfg.read_text(encoding="utf-8") == before  # 两次都未落盘


def test_put_reloads_live_settings_and_evicts_caches(tmp_path):
    """热重载：app.state.settings 换新 + 会话/项目缓存清空（下次请求按新配置重建）。"""
    client, _cfg, _novels = _make_client(tmp_path)
    client.app.state.sessions["钉子"] = object()
    client.app.state.stores["钉子"] = object()
    resp = client.put("/api/config", json={
        "providers": {"a": {"base_url": "https://a2", "api_key": "ka2",
                            "lite": "a-lite", "standard": "a-std", "pro": "a-pro"}},
        "default_provider": "a",
        "default_tier": "lite",
        "tier_provider": {},
    })
    assert resp.status_code == 200
    assert client.app.state.settings.default_tier == "lite"
    assert client.app.state.settings.providers["a"].base_url == "https://a2"
    assert client.app.state.sessions == {}
    assert client.app.state.stores == {}


def test_put_without_config_path_409(tmp_path):
    """create_app 未传 config_path（嵌入/测试场景）：PUT 如实 409。"""
    settings = Settings(library_root=tmp_path / "novels", providers={},
                        default_provider="", default_tier="standard", web_verify=True)
    client = TestClient(create_app(settings))
    resp = client.put("/api/config", json={
        "providers": {"a": {"base_url": "https://a", "api_key": "k",
                            "lite": "l", "standard": "s", "pro": "p"}},
        "default_provider": "a",
    })
    assert resp.status_code == 409
