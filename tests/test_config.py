"""tests for harness.config — 两级 TOML 配置加载（全局 + 项目级）。"""

from pathlib import Path

from harness.config import load_settings


def test_defaults_when_no_files():
    # load_settings 调用期求值 Path.home()：home 隔离由 tests/conftest.py 的
    # _isolate_env 提供（patch Path.home——HOME env 在 Windows 对 Path.home() 无效）
    s = load_settings()
    assert s.library_root == Path.home() / "novels"
    assert s.web_verify is True          # 拍板⑩
    assert s.providers == {}


def test_missing_provider_field_raises(tmp_path):
    g = tmp_path / "config.toml"
    g.write_text('[providers.deepseek]\nbase_url = "https://api.deepseek.com"\n'
                 'api_key = "k"\nlite = "deepseek-chat"\nstandard = "deepseek-chat"\n',
                 encoding="utf-8")  # 缺 pro
    try:
        load_settings(global_path=g)
    except ValueError as exc:
        assert "pro" in str(exc) and "deepseek" in str(exc)
    else:
        raise AssertionError("缺字段的 provider 表应抛 ValueError")


def test_global_file_parsed(tmp_path):
    g = tmp_path / "config.toml"
    g.write_text('library_root = "D:/novels"\nweb_verify = false\n'
                 '[providers.deepseek]\nbase_url = "https://api.deepseek.com"\n'
                 'api_key = "k"\nlite = "deepseek-chat"\nstandard = "deepseek-chat"\npro = "deepseek-reasoner"\n'
                 'default_provider = "deepseek"\n', encoding="utf-8")
    s = load_settings(global_path=g)
    assert s.library_root == Path("D:/novels")
    assert s.web_verify is False
    assert s.providers["deepseek"].pro == "deepseek-reasoner"


def test_project_override_wins(tmp_path):
    g = tmp_path / "g.toml"; g.write_text('default_tier = "standard"\n', encoding="utf-8")
    p = tmp_path / "p.toml"; p.write_text('default_tier = "pro"\n', encoding="utf-8")
    assert load_settings(global_path=g, project_path=p).default_tier == "pro"


# ------------------------------------------------------------------ tier_provider 三档映射（2026-11-25 用户拍板）

def _write_global(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_tier_provider_loaded(tmp_path):
    """三档各自配 provider：tier_provider 表进 Settings；没写的档位由调用点回落。"""
    from harness.config import load_settings

    path = _write_global(tmp_path, (
        'default_provider = "a"\n'
        'tier_provider = { pro = "b" }\n'
        '[providers.a]\nbase_url = "https://a"\napi_key = "k"\n'
        'lite = "a-lite"\nstandard = "a-std"\npro = "a-pro"\n'
        '[providers.b]\nbase_url = "https://b"\napi_key = "k"\n'
        'lite = "b-lite"\nstandard = "b-std"\npro = "b-pro"\n'
    ))
    s = load_settings(global_path=path)
    assert s.tier_provider == {"pro": "b"}


def test_tier_provider_bad_keys_or_values_raise(tmp_path):
    """tier_provider 校验：档位键只许 lite/standard/pro、值必须是字符串。"""
    import pytest

    from harness.config import load_settings

    base = (
        'default_provider = "a"\n'
        '{extra}'
        '[providers.a]\nbase_url = "https://a"\napi_key = "k"\n'
        'lite = "a-lite"\nstandard = "a-std"\npro = "a-pro"\n'
    )
    with pytest.raises(ValueError, match="tier_provider"):
        load_settings(global_path=_write_global(
            tmp_path, base.format(extra='tier_provider = { proo = "a" }\n')))
    with pytest.raises(ValueError, match="tier_provider"):
        load_settings(global_path=_write_global(
            tmp_path, base.format(extra="tier_provider = { pro = 1 }\n")))


def test_resolve_tier_providers_fallback_and_errors(tmp_path):
    """resolve_tier_providers：写了的档位用映射，没写的回落 default_provider；
    映射到不存在的 provider → ValueError 点名缺失档（fail loud，不静默 stub）。"""
    import pytest

    from harness.config import load_settings, resolve_tier_providers

    path = _write_global(tmp_path, (
        'default_provider = "a"\n'
        'tier_provider = { pro = "b" }\n'
        '[providers.a]\nbase_url = "https://a"\napi_key = "k"\n'
        'lite = "a-lite"\nstandard = "a-std"\npro = "a-pro"\n'
        '[providers.b]\nbase_url = "https://b"\napi_key = "k"\n'
        'lite = "b-lite"\nstandard = "b-std"\npro = "b-pro"\n'
    ))
    s = load_settings(global_path=path)
    tiers = resolve_tier_providers(s)
    assert tiers["lite"].base_url == "https://a"      # 未写档位回落 default_provider
    assert tiers["standard"].base_url == "https://a"
    assert tiers["pro"].base_url == "https://b"       # 写了的走映射

    bad = _write_global(tmp_path, (
        'default_provider = "a"\n'
        'tier_provider = { pro = "ghost" }\n'
        '[providers.a]\nbase_url = "https://a"\napi_key = "k"\n'
        'lite = "a-lite"\nstandard = "a-std"\npro = "a-pro"\n'
    ))
    with pytest.raises(ValueError, match="pro"):
        resolve_tier_providers(load_settings(global_path=bad))
