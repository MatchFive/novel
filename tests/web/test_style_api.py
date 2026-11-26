"""P43-T4：文风 API——style skill（.harness/skills/style/SKILL.md）查看/原子写回。

契约（计划 Task 4 Interfaces）：
- ``GET /api/project/{pid}/style`` → ``{"exists": bool, "content": str}``（全文往返）。
- ``PUT .../style`` body ``{"content": str}`` → ``{"saved": true}``；
  空白 400；坏 frontmatter 400 且**磁盘原文件逐字节不动**（写坏 = style 钩子静默失效，
  反目标）；**无 run-active 409**（裁决 3：run 中改文风、下一拍生效是特性）。
"""
import pytest
from fastapi.testclient import TestClient

from harness.config import Settings
from harness.stylecollect import STYLE_SKILL_PATH

GOOD = "---\nname: style\ndescription: 项目级文风档案\n---\n\n# 文风\n\n句式短促，少用长修饰。\n"
BAD = "---\nname: [未闭合\n---\n正文\n"


@pytest.fixture
def settings(tmp_path):
    return Settings(
        library_root=tmp_path / "novels",
        providers={},
        default_provider="",
        default_tier="standard",
        web_verify=True,
    )


@pytest.fixture
def client(settings):
    from harness.web.app import create_app

    return TestClient(create_app(settings))


@pytest.fixture
def pid(client):
    resp = client.post("/api/projects", json={"title": "文风书"})
    assert resp.status_code == 200
    return resp.json()["id"]


def _skill_file(settings, pid):
    return settings.library_root / pid / STYLE_SKILL_PATH


def test_get_style_absent(client, pid):
    got = client.get(f"/api/project/{pid}/style").json()
    assert got == {"exists": False, "content": ""}


def test_put_then_get_roundtrip(client, pid, settings):
    resp = client.put(f"/api/project/{pid}/style", json={"content": GOOD})
    assert resp.status_code == 200
    assert resp.json()["saved"] is True
    assert _skill_file(settings, pid).read_text(encoding="utf-8") == GOOD

    got = client.get(f"/api/project/{pid}/style").json()
    assert got == {"exists": True, "content": GOOD}


def test_put_style_bad_frontmatter_400_file_untouched(client, pid, settings):
    """Review Focus #3：坏 frontmatter → 400 且原文件逐字节不动。"""
    client.put(f"/api/project/{pid}/style", json={"content": GOOD})
    snapshot = _skill_file(settings, pid).read_bytes()

    resp = client.put(f"/api/project/{pid}/style", json={"content": BAD})

    assert resp.status_code == 400
    assert _skill_file(settings, pid).read_bytes() == snapshot


def test_put_blank_content_400(client, pid, settings):
    resp = client.put(f"/api/project/{pid}/style", json={"content": "  \n "})
    assert resp.status_code == 400
    assert not _skill_file(settings, pid).exists()


def test_put_style_while_runner_alive_200(client, pid, monkeypatch):
    """裁决 3：run 进行中 PUT 文风仍 200（无 409 守卫——下一拍生效是特性）。"""
    monkeypatch.setattr(client.app.state.runner, "alive", lambda: True)
    resp = client.put(f"/api/project/{pid}/style", json={"content": GOOD})
    assert resp.status_code == 200
