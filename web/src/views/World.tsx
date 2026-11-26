/// 世界观视图（P43-T6）：按分类分组的条目卡 + 条目级增删改（写回 world.md）。
/// 契约：GET/PUT/DELETE /api/project/{id}/world(/entries)（app.py P43-T3）。
/// 删除不可逆 → 内联确认卡；importance 存量旧值放行（裁决 4：下拉追加原值选项）。

import { useCallback, useEffect, useMemo, useState } from "react";
import { apiDelete, apiGet, apiPut } from "../api/client";
import type { WorldEntry, WorldEntryBody, WorldResponse } from "../api/types";
import { ViewError } from "../components/ViewError";
import { useSession } from "../state/session";

const IMPORTANCE_OPTIONS = ["高", "中", "低"];

interface FormState {
  original_title: string; // "" = 新增
  title: string;
  category: string;
  importance: string;
  summary: string;
  content: string;
}

const EMPTY_FORM: FormState = {
  original_title: "", title: "", category: "", importance: "中", summary: "", content: "",
};

export function World() {
  const { projectId } = useSession();
  const [entries, setEntries] = useState<WorldEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState<FormState | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);

  const base = `/api/project/${encodeURIComponent(projectId)}/world`;

  const reload = useCallback(() => {
    setEntries(null);
    setError(null);
    apiGet<WorldResponse>(base)
      .then((r) => setEntries(r.entries))
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
  }, [base]);

  useEffect(() => {
    reload();
  }, [reload]);

  const categories = useMemo(
    () => [...new Set((entries ?? []).map((e) => e.category))],
    [entries],
  );

  const byCategory = useMemo(() => {
    const map = new Map<string, WorldEntry[]>();
    for (const e of entries ?? []) {
      const list = map.get(e.category) ?? [];
      list.push(e);
      map.set(e.category, list);
    }
    return [...map.entries()];
  }, [entries]);

  function openEdit(entry: WorldEntry) {
    setFormError(null);
    setConfirmDelete(null);
    setForm({ original_title: entry.title, title: entry.title, category: entry.category,
              importance: entry.importance, summary: entry.summary, content: entry.content });
  }

  async function save() {
    if (!form) return;
    setSaving(true);
    setFormError(null);
    const body: WorldEntryBody = { ...form };
    try {
      await apiPut(`${base}/entries`, body);
      setForm(null);
      reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  async function remove(title: string) {
    setError(null);
    try {
      await apiDelete(`${base}/entries?title=${encodeURIComponent(title)}`);
      setConfirmDelete(null);
      reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  if (error && !entries) return <ViewError message={error} onRetry={reload} />;
  if (!entries) return <div className="view"><p className="muted">加载中…</p></div>;

  return (
    <div className="view">
      <div className="view-header">
        <h2>世界观（{entries.length}）</h2>
        {!form && (
          <button type="button" className="btn-ghost"
                  onClick={() => { setFormError(null); setForm({ ...EMPTY_FORM }); }}>
            ＋ 新增条目
          </button>
        )}
      </div>

      {form && (
        <div className="world-form">
          <h3>{form.original_title ? `编辑：${form.original_title}` : "新增条目"}</h3>
          <label>
            标题
            <input value={form.title}
                   onChange={(e) => setForm({ ...form, title: e.target.value })} />
          </label>
          <label>
            分类
            <input value={form.category} list="world-categories" placeholder="未分类"
                   onChange={(e) => setForm({ ...form, category: e.target.value })} />
            <datalist id="world-categories">
              {categories.map((c) => <option key={c} value={c} />)}
            </datalist>
          </label>
          <label>
            重要度
            <select value={form.importance}
                    onChange={(e) => setForm({ ...form, importance: e.target.value })}>
              {IMPORTANCE_OPTIONS.map((v) => <option key={v} value={v}>{v}</option>)}
              {/* 裁决 4：存量旧值（如「极高」）放行——追加原值选项，不静默改数据 */}
              {!IMPORTANCE_OPTIONS.includes(form.importance) && (
                <option value={form.importance}>{form.importance}（原值）</option>
              )}
            </select>
          </label>
          <label>
            摘要
            <textarea rows={2} value={form.summary}
                      onChange={(e) => setForm({ ...form, summary: e.target.value })} />
          </label>
          <label>
            正文
            <textarea rows={6} value={form.content}
                      onChange={(e) => setForm({ ...form, content: e.target.value })} />
          </label>
          {formError && <p className="error-text">{formError}</p>}
          <div className="world-form-actions">
            <button type="button" className="btn-primary" disabled={saving}
                    onClick={() => void save()}>
              {saving ? "保存中…" : "保存"}
            </button>
            <button type="button" className="btn-ghost" onClick={() => setForm(null)}>
              取消
            </button>
          </div>
        </div>
      )}

      {entries.length === 0 && !form && (
        <p className="muted empty-hint">
          （还没有世界观条目——点「新增条目」创建，或让 agent 在写作中自动构建）
        </p>
      )}

      {byCategory.map(([category, list]) => (
        <section key={category} className="world-category">
          <h3>{category}（{list.length}）</h3>
          {list.map((e) => (
            <div key={e.title} className="world-entry">
              <details>
                <summary>
                  <span className="world-entry-title">{e.title}</span>
                  <span className={`badge importance-${e.importance}`}>{e.importance}</span>
                  {e.summary && <span className="muted world-entry-summary">{e.summary}</span>}
                </summary>
                {e.content
                  ? <p className="world-entry-content">{e.content}</p>
                  : <p className="muted">（无正文）</p>}
              </details>
              <div className="world-entry-actions">
                <button type="button" className="btn-ghost" onClick={() => openEdit(e)}>
                  编辑
                </button>
                {confirmDelete === e.title ? (
                  <span className="world-delete-confirm">
                    删除后不可恢复，确认？
                    <button type="button" className="btn-danger"
                            onClick={() => void remove(e.title)}>
                      确认删除
                    </button>
                    <button type="button" className="btn-ghost"
                            onClick={() => setConfirmDelete(null)}>
                      取消
                    </button>
                  </span>
                ) : (
                  <button type="button" className="btn-ghost"
                          onClick={() => { setConfirmDelete(e.title); setForm(null); }}>
                    删除
                  </button>
                )}
              </div>
            </div>
          ))}
        </section>
      ))}
      {error && <p className="error-text">{error}</p>}
    </div>
  );
}
