/// 文风视图（P43-T7）：项目级文风档案（.harness/skills/style/SKILL.md）全文查看/编辑/创建。
/// 契约：GET/PUT /api/project/{id}/style（app.py P43-T4）；保存即生效（写作时每拍重读）。
/// 固定提示：重新运行文风采集（/stylecollect）会覆盖此处的手工修改。

import { useCallback, useEffect, useState } from "react";
import { apiGet, apiPut } from "../api/client";
import type { StyleResponse } from "../api/types";
import { ViewError } from "../components/ViewError";
import { useSession } from "../state/session";

/** 空态「创建档案」的模板：合法 frontmatter + 骨架小节（坏 frontmatter 后端会 400 拒存）。 */
const TEMPLATE = `---
name: style
description: 项目级文风档案（手工创建，写作时自动注入）
---

# 文风

【文风档案（手工设定，务必贯彻）】
- 句式：
- 视角与人称：
- 节奏：
- 用词偏好：
- 禁忌：

只模仿笔法，不照搬任何具体作品的情节与设定。
`;

export function Style() {
  const { projectId } = useSession();
  const [doc, setDoc] = useState<StyleResponse | null>(null);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const base = `/api/project/${encodeURIComponent(projectId)}/style`;

  const reload = useCallback(() => {
    setDoc(null);
    setError(null);
    apiGet<StyleResponse>(base)
      .then((r) => {
        setDoc(r);
        setDraft(r.content);
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
  }, [base]);

  useEffect(() => {
    reload();
  }, [reload]);

  async function save() {
    setSaving(true);
    setSaveError(null);
    setNotice(null);
    try {
      await apiPut(base, { content: draft });
      setNotice("已保存——下一次写作节拍起生效。");
      reload();
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  if (error && !doc) return <ViewError message={error} onRetry={reload} />;
  if (!doc) return <div className="view"><p className="muted">加载中…</p></div>;

  return (
    <div className="view">
      <div className="view-header"><h2>文风</h2></div>
      <p className="muted">
        文风档案 = 项目级 style skill，写作时自动注入。重新运行文风采集（REPL
        /stylecollect）会覆盖此处的手工修改。
      </p>

      {!doc.exists && !draft && (
        <div className="style-empty">
          <p className="muted empty-hint">
            （还没有文风档案——在此直接创建，或在 REPL 用 /stylecollect 从样本文字采集生成）
          </p>
          <button type="button" className="btn-ghost"
                  onClick={() => setDraft(TEMPLATE)}>
            创建档案（模板）
          </button>
        </div>
      )}

      {(doc.exists || draft) && (
        <div className="style-editor">
          <textarea
            className="style-textarea"
            rows={24}
            value={draft}
            onChange={(e) => { setDraft(e.target.value); setNotice(null); }}
            spellCheck={false}
          />
          {saveError && <p className="error-text">{saveError}</p>}
          {notice && <p className="settings-notice">{notice}</p>}
          <div className="world-form-actions">
            <button type="button" className="btn-primary"
                    disabled={saving || draft === doc.content}
                    onClick={() => void save()}>
              {saving ? "保存中…" : "保存"}
            </button>
            {draft !== doc.content && (
              <button type="button" className="btn-ghost"
                      onClick={() => { setDraft(doc.content); setSaveError(null); }}>
                还原
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
