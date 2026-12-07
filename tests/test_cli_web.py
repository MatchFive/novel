"""P52：``harness web --host``——局域网访问支持（默认仍 127.0.0.1 本机单用户）。"""
from pathlib import Path


def test_web_host_flag_passed_to_uvicorn(monkeypatch):
    """--host 透传 uvicorn.run：缺省 127.0.0.1（原行为不变），显式 0.0.0.0 局域网可访。"""
    import uvicorn

    import harness.web.app as web_app
    from harness import cli

    captured = {}

    class _Settings:
        library_root = Path("x")

    monkeypatch.setattr(cli, "load_settings", lambda: _Settings())
    monkeypatch.setattr(web_app, "create_app", lambda settings, config_path=None: object())
    monkeypatch.setattr(uvicorn, "run",
                        lambda app, host, port: captured.update(host=host, port=port))

    assert cli._web_main(["--no-browser"]) == 0
    assert captured["host"] == "127.0.0.1"          # 默认不放开
    assert cli._web_main(["--no-browser", "--host", "0.0.0.0"]) == 0
    assert captured["host"] == "0.0.0.0"
