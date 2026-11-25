/// 项目管理 API（2026-11-25 用户拍板）：删除项目 + 打开项目文件夹。
/// DELETE 是整目录物理删除且不可恢复——调用方必须先弹确认卡（App.tsx Bookshelf）。

import { apiDelete, apiPost, apiPut } from "./client";

/** 重命名：改 README 题头，项目 id（目录 slug）不变。 */
export function renameProject(projectId: string, title: string): Promise<{ id: string; title: string }> {
  return apiPut<{ id: string; title: string }>(
    `/api/projects/${encodeURIComponent(projectId)}`,
    { title },
  );
}

export function deleteProject(projectId: string): Promise<{ ok: boolean }> {
  return apiDelete<{ ok: boolean }>(`/api/projects/${encodeURIComponent(projectId)}`);
}

/** 拉起系统文件管理器定位到项目根（路径由后端注册表解析，不接受任意路径）。 */
export function openProjectFolder(projectId: string): Promise<{ ok: boolean }> {
  return apiPost<{ ok: boolean }>(
    `/api/projects/${encodeURIComponent(projectId)}/open_folder`,
  );
}
