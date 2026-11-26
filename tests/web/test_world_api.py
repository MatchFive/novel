"""P43-T3：世界观 API——world_view + 条目增删改端点。

契约（计划 Task 3 Interfaces）：
- ``GET /api/project/{pid}/world`` → ``{"entries": [{title,category,summary,content,importance}]}``
- ``PUT .../world/entries``：original_title 空=新增（撞名 409）；非空=编辑（未知 404；
  题/分类未变走 upsert 原地替换，变了走 replace_world_entry 删旧添新）；
  title 空白 400；importance 空白→「中」、存量任意旧值放行（裁决 4）。
- ``DELETE .../world/entries?title=...``（query param，title 可含 ``/``）→ 404 未知。
"""
import pytest
from fastapi.testclient import TestClient

from harness.config import Settings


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
    resp = client.post("/api/projects", json={"title": "世界观书"})
    assert resp.status_code == 200
    return resp.json()["id"]


def _entry(title="境界体系", category="修炼", summary="s", content="c", importance="高",
           original_title=""):
    return {"original_title": original_title, "title": title, "category": category,
            "summary": summary, "content": content, "importance": importance}


def test_world_roundtrip_add_edit_delete(client, pid):
    # 新增
    resp = client.put(f"/api/project/{pid}/world/entries", json=_entry())
    assert resp.status_code == 200
    assert resp.json()["saved"] is True
    assert resp.json()["entry"]["title"] == "境界体系"

    got = client.get(f"/api/project/{pid}/world").json()
    assert got["entries"] == [{"title": "境界体系", "category": "修炼", "summary": "s",
                               "content": "c", "importance": "高"}]

    # 编辑：改题 + 改分类（replace 路径）
    resp = client.put(f"/api/project/{pid}/world/entries",
                      json=_entry(title="炼气十二层", category="修炼·境界",
                                  original_title="境界体系"))
    assert resp.status_code == 200
    got = client.get(f"/api/project/{pid}/world").json()
    assert [e["title"] for e in got["entries"]] == ["炼气十二层"]
    assert got["entries"][0]["category"] == "修炼·境界"

    # 删除
    resp = client.delete(f"/api/project/{pid}/world/entries",
                         params={"title": "炼气十二层"})
    assert resp.status_code == 200
    assert resp.json()["deleted"] is True
    assert client.get(f"/api/project/{pid}/world").json()["entries"] == []


def test_put_new_with_existing_title_409(client, pid):
    client.put(f"/api/project/{pid}/world/entries", json=_entry())
    resp = client.put(f"/api/project/{pid}/world/entries",
                      json=_entry(category="别的分类", content="覆盖尝试"))
    assert resp.status_code == 409
    got = client.get(f"/api/project/{pid}/world").json()
    assert got["entries"][0]["content"] == "c"  # 原条目不动


def test_put_unknown_original_404(client, pid):
    resp = client.put(f"/api/project/{pid}/world/entries",
                      json=_entry(original_title="不存在"))
    assert resp.status_code == 404


def test_put_blank_title_400(client, pid):
    resp = client.put(f"/api/project/{pid}/world/entries", json=_entry(title="   "))
    assert resp.status_code == 400


def test_put_importance_legacy_value_passes(client, pid):
    """裁决 4：存量任意重要度旧值放行（不强制三值）。"""
    resp = client.put(f"/api/project/{pid}/world/entries",
                      json=_entry(importance="极高"))
    assert resp.status_code == 200
    got = client.get(f"/api/project/{pid}/world").json()
    assert got["entries"][0]["importance"] == "极高"
    # 空白 → 缺省「中」
    resp = client.put(f"/api/project/{pid}/world/entries",
                      json=_entry(title="另一条", importance="  "))
    assert resp.status_code == 200
    got = client.get(f"/api/project/{pid}/world").json()
    assert next(e for e in got["entries"] if e["title"] == "另一条")["importance"] == "中"


def test_delete_entry_title_with_slash_via_query(client, pid):
    """Review Focus #1：含 ``/`` 的 title 经 query param 删除（不进 path segment）。"""
    resp = client.put(f"/api/project/{pid}/world/entries",
                      json=_entry(title="功法/武技", category="修炼"))
    assert resp.status_code == 200
    resp = client.delete(f"/api/project/{pid}/world/entries",
                         params={"title": "功法/武技"})
    assert resp.status_code == 200
    assert client.get(f"/api/project/{pid}/world").json()["entries"] == []
    # 未知 title → 404
    assert client.delete(f"/api/project/{pid}/world/entries",
                         params={"title": "不存在"}).status_code == 404


def test_put_replace_race_returns_404_not_false_saved(client, pid, monkeypatch):
    """终审 #1：read 与 replace 之间 original 消失（run 中 agent 改名/删——裁决 3 允许
    run 中编辑，竞态被明确放行）→ replace_world_entry 返回 False，端点必须 404，
    不得报假「saved」。"""
    from harness.store.project import ProjectStore

    client.put(f"/api/project/{pid}/world/entries", json=_entry())
    monkeypatch.setattr(ProjectStore, "replace_world_entry",
                        lambda self, *a, **k: False)

    resp = client.put(f"/api/project/{pid}/world/entries",
                      json=_entry(title="新题", original_title="境界体系"))

    assert resp.status_code == 404


def test_edit_keeps_other_entries_verbatim(client, pid, settings):
    """端到端：改一条后，文件中其他条目块逐字不变。"""
    client.put(f"/api/project/{pid}/world/entries", json=_entry())
    client.put(f"/api/project/{pid}/world/entries",
               json=_entry(title="南疆", category="地理", summary="s3", content="c3",
                           importance="低"))
    world = settings.library_root / pid / "world.md"
    before = world.read_text(encoding="utf-8")

    client.put(f"/api/project/{pid}/world/entries",
               json=_entry(title="南疆新", category="地理·南", original_title="南疆"))

    after = world.read_text(encoding="utf-8")
    block_before = before[before.index("### 境界体系"):before.index("## 地理")]
    assert block_before in after
