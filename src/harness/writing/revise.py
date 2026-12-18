# 来源：语义移植自 web_dream（d:/project/web_dream/backend/app/workflows/draft_workflow.py
# 的 _revise/_revise_by_beat/_rewrite_beat/_revise_whole/_flavor_targets/_deaify/
# _route_after_review/revise_until_converged，行号锚点见 task-7-brief.md；判据/公式/
# 常量值不改，逐项偏离见 task-7-report.md）。
"""修正收敛循环 + deaify 两阶段收口（P3 写作链 Task 7）。

`revise_until_converged`：blocking 意见三级路由——零 LLM 定点替换（`apply_replace_issues`）
→ 按拍重写（`locate_for_target`+`beat_index_at` 半开口径定位，≤MAX_BEAT_REWRITES 拍，
新拍 <50% 保留原拍，`splice_with_spans` 保 spans）→ 整章重写（仅 outline/length_over
类结构性问题；常规 <70% 保留原版，length_over 压缩档下限换目标 ×0.85、spans 作废）；
每轮复审（重跑 draft_review），**收敛守卫**：blocking 计数不再严格减少即停（P41 放宽：
length_over 在压且正文严格变短时同数也收）、硬顶 MAX_REVISE，全程 best 跟踪（返回问题
最少的那一版）。

`deaify_if_needed`：Spot-Fix 2.0 区间定点去味（≤DEAIFY_ROUNDS 轮，`report.targets(20)` +
味检/审核引文 → 句界扩展合并 → `<<<EDIT_i>>>` 标记区间 → draft_deaify_edits，区间外逐字节
保留，区间合计 [-12%, +8%] 预算，事实锚点/句长 CV/整章 88%–115% 防自伤护栏，大改/结构修复
过跨模型双盲 A/B 裁判）；`structural_quotes` 非空或仍 serious 且定点未落地时追加 ≤1 轮段界
叙事结构修复（已废除整章流式重写兜底）。

持久化归 writing.py：本模块只改内存中的 body/spans/doc.meta，**绝不落盘**；LLM 调用失败
→ 该轮放弃、保留本轮前正文（reason 绝不穿透到观测层——revise 不拼观测）。
"""
from __future__ import annotations

import logging

from harness.llm.client import OpenAICompatClient
from harness.llm.policy import resolve_max_tokens
from harness.prompts.loader import PromptLoader
from harness.store.project import ChapterDoc, ProjectStore
from harness.text import count_words
from harness.tools.base import (
    UsageMeter,
    complete_structured,
    extract_json,
    stream_collected,
    stream_structured,
)
from harness.writing.context import (
    _DEFAULT_SURFACE_INSTRUCTION,
    build_deaify_edits_vars,
    build_review_vars,
    build_revise_vars,
    build_rewrite_beat_vars,
    cast_cards_block,
    project_style_body,
)
from harness.writing.deslop import (
    check_length_band,
    expand_to_paragraphs,
    expand_to_sentences,
    is_flattened,
    judge_deslop_candidate,
    lost_anchors,
    merge_spans,
    render_marked_text,
    splice_marked_edits,
)
from harness.writing.flavor import (
    FlavorHit,
    FlavorReport,
    detect,
    flavor_brief,
)
from harness.writing.pure import (
    DEAIFY_ROUNDS,
    DEAIFY_SCORE_EPS,
    EDIT_LEN_FACTOR,
    EDIT_LEN_PAD,
    FULL_REWRITE_TYPES,
    KEEP_BEAT_FACTOR,
    LENGTH_SHORT_FACTOR,
    MAX_BEAT_REWRITES,
    MAX_REVISE,
    REPORT_ONLY_TYPES,
    WRITING_ROUTING,
    apply_replace_issues,
    beat_index_at,
    beat_over_line,
    ends_sentence,
    is_keep_whole,
    locate_for_target,
    max_chars_rewrite_beat,
    normalize_edges,
    normalize_issues,
    resolve_task_model,
    splice_with_spans,
)

__all__ = ["deaify_if_needed", "revise_until_converged"]

log = logging.getLogger("writing.revise")

# deaify_if_needed 的签名（Task 6 冻结）不含 settings，provider 从最近一次
# revise_until_converged 调用缓存（管线内两者同章同 provider 紧邻调用）；独立调用时
# 回退取 client 构造时的 provider（OpenAICompatClient 私有属性，仅作兜底）。
# P57：缓存扩为 (provider, settings)——写作路由解析需要 settings.writing_provider；
# settings 缓存缺失 → 门面行为（现状，不炸）。
_LAST_PROVIDER: list = [None]
_LAST_SETTINGS: list = [None]


class _RoundFailed(Exception):
    """本轮 revise/deaify 的 LLM 调用失败：放弃该轮，收敛循环停用当前最佳稿。。"""


def _model(task: str, provider, tier: str) -> str:
    """P57：任务级模型解析（写作任务走 writing_provider，门面兜底）。

    settings 从 revise_until_converged 缓存取；缓存无 settings（独立调用兜底）
    → 构造一个 writing_provider="" 的匿名视角 → 行为与改动前面门逐字一致。
    """
    settings = _LAST_SETTINGS[0]
    if settings is None:
        from typing import ClassVar

        class _Facade:
            writing_provider: ClassVar[str] = ""
            providers: ClassVar[dict] = {}
        return resolve_task_model(_Facade(), provider, task, tier)  # type: ignore[arg-type]
    return resolve_task_model(settings, provider, task, tier)


def _system(prompts: PromptLoader) -> str:
    """创作类任务 system = global.base_prompt（模板缺失不炸，seed load_prompt 同款容错）。"""
    try:
        return prompts.get("global.base_prompt")
    except (KeyError, OSError):
        return ""


def _extract_obj(text: str) -> object | None:
    """结构化输出的默认 extract：首个可解析 JSON 对象（结构校验交给调用方）。"""
    value = extract_json(text)
    return value if isinstance(value, dict) else None


def _issues_text(issues: list[dict]) -> str:
    """按拍/整章重写送审的意见清单（seed `f"· [{type}] {issue} → {suggestion}"` 同款）。"""
    return "\n".join(
        f"· [{i.get('type', '')}] {i.get('issue', '')} → {i.get('suggestion', '')}"
        for i in issues)


def _length_issue(short: bool, words: int, target: int) -> dict:
    """字数护栏问题（tools/writing.py `_length_issue` 同文案；length ∈ REPORT_ONLY_TYPES）。

    复审后重算——快照的 issues 要带上最新字数判定；不复用 tools.writing 私有名以保持
    依赖单向（tools.writing 惰性 import 本模块）。
    """
    if short:
        return {"type": "length",
                "issue": (f"字数不足：目标约 {target} 字，实际约 {words} 字"
                          "（多半是本章细纲内容不够，不是写得不够长）"),
                "suggestion": ("补本章细纲的节拍（或重新拆章让情节展开得更充分）后再写；"
                               "**不要注水**——注水会让问题被掩盖、看不出来。")}
    return {"type": "length",
            "issue": (f"字数超标：目标约 {target} 字，实际约 {words} 字"
                      "（逐拍写作没按每拍字数上限收敛，或该情节该拆成更多章）"),
            "suggestion": ("按每拍字数上限收紧明显超长的节拍（不整章注水/堆砌细节），"
                           "或在拆章阶段把该情节拆成更多章后再写。")}


def _length_over_issue(words: int, target: int, cap: int) -> dict:
    """超章长硬顶问题（P41；tools/writing.py `_length_over_issue` 同文案，依赖单向不互引）。

    type=length_over ∈ FULL_REWRITE_TYPES → blocking，复审后仍超顶时重新生成，
    驱动下一轮整章压缩；与 report-only 的 `_length_issue` 分工见 writing.py 注释。
    """
    return {"type": "length_over",
            "issue": (f"字数超硬顶：本章硬顶 {cap} 字（目标约 {target} 字），"
                      f"实际约 {words} 字——必须压缩到硬顶以内"),
            "suggestion": (f"整章压缩到 {cap} 字以内：收紧明显超长的节拍、删并重复"
                           "描写与冗余过渡，保留情节骨架与关键伏笔；不得砍成梗概"
                           f"（低于约 {int(target * LENGTH_SHORT_FACTOR)} 字视为过度压缩）。")}


def _edit_tuples(targets: list, edits: list) -> list[tuple[int, int, str]]:
    """定点去味的「编号 → 新片段」→ `(start, end, 替换文本)`（seed 318-348 逐字判据）。

    **长度护栏**：replacement 明显长于原文（>EDIT_LEN_FACTOR× 且多 EDIT_LEN_PAD 字以上）
    时丢弃该条——模型偶发把「改写一个片段」写成一整句/一整段，与邻近原文撞车后正文出现
    重复句。丢弃即保留原文，宁少勿滥。
    """
    repl: dict[int, str] = {}
    for item in edits:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get("index"))
        except (TypeError, ValueError):
            continue
        new = str(item.get("replacement") or "").strip()
        if new:
            repl[idx] = new
    out: list[tuple[int, int, str]] = []
    for idx, new in repl.items():
        if not 1 <= idx <= len(targets):
            continue
        hit = targets[idx - 1]
        quote = hit.quote or ""
        if quote and len(new) > len(quote) * EDIT_LEN_FACTOR + EDIT_LEN_PAD:
            log.info("定点去味：第 %d 条改写明显变长（%d → %d 字），丢弃以免与上下文重复",
                     idx, len(quote), len(new))
            continue
        out.append((hit.start, hit.end or (hit.start + len(quote)), new))
    return out


def _splice_edits(text: str, edits: list[tuple[int, int, str]]) -> str:
    """从后往前就地替换若干 edit（前面偏移不失效）；重叠/越界的 edit 跳过（seed 218-240 判据）。

    与已替换区间重叠的跳过——套路/引文会互相嵌套；一条都没换成时原样返回。
    拼接边界标点归一（P47-3，批修 5 处「。，」「。：」实锤）：改写尾带句末点而原文
    截在句中时会拼出双标点——原文是续接符（，；：、）则去改写尾句点（原句未断），
    原文也是句末点则吞掉原文那个。
    """
    out = text
    last_start = len(out) + 1
    for start, end, repl in sorted(edits, key=lambda e: e[0], reverse=True):
        if not (0 <= start < end <= len(out)) or end > last_start:
            continue
        nxt = out[end] if end < len(out) else ""
        if repl and repl[-1] in "。！？!?":
            if nxt and nxt in "，；：、":            # nxt=""（章尾）不是续接符——空串 in 任何串为 True
                repl = repl[:-1]
            elif nxt and nxt in "。！？!?" and end + 1 <= last_start:
                end += 1
        out = out[:start] + repl + out[end:]
        last_start = start
    return out


# ---------------------------------------------------------------- 三级修正（单轮）

async def _rewrite_beat(*, provider, llm, prompts, emit, doc, materials,
                        beat_text: str, prev_text: str, next_text: str,
                        issues: list[dict],
                        meter: UsageMeter | None = None) -> str:
    """让模型只重写一拍（task.draft_rewrite_beat，std/0.6 流式；seed 1153-1169）。"""
    tier, temp, mt = WRITING_ROUTING["task.draft_rewrite_beat"]
    prompt = prompts.render(
        "task.draft_rewrite_beat",
        **build_rewrite_beat_vars(materials, beat_text, prev_text, next_text, issues))
    text, use, reason = await stream_collected(
        llm, model=_model("task.draft_rewrite_beat", provider, tier), temperature=temp, max_tokens=mt,
        system=_system(prompts), prompt=prompt,
        max_chars=max_chars_rewrite_beat(len(beat_text)))
    if meter is not None:
        meter.add(use)   # usage 入账（拿到即记：失败的调用也烧了 token）
    if reason:
        raise _RoundFailed(reason)
    emit("draft_progress", {"seq": doc.seq, "beat": 0, "chars": len(text),
                            "phase": "revising"})
    return text


async def rewrite_overlong_beat(*, provider, llm, prompts, emit, doc, materials,
                                beat_text: str, prev_text: str, next_text: str,
                                budget: int,
                                meter: UsageMeter | None = None) -> str:
    """P45 超长拍重写：让模型把**这一拍**收紧到预算附近（复用 task.draft_rewrite_beat）。

    合成一条 length 意见走既有按拍重写管线（prompt/流式/额度全复用，不另造模板）。
    ``_RoundFailed``（api/timeout/bad_json 等确定性失败）→ 返回 ``""``——**不抛出**：
    拍级重写失败不得判死整章，调用方保留当前最短稿继续。
    """
    issue = {"type": "length",
             "issue": (f"本拍超长：预算约 {budget} 字，实际 {len(beat_text)} 字"
                       f"——必须收紧到 {budget}~{beat_over_line(budget)} 字之间，不要低于下限"),
             "suggestion": ("删冗余描写与重复信息，保留动作/对白/关键信息；"
                            "开头与结尾的转场、因果衔接句必须保留，不得砍断上下文；"
                            "只写本拍，不得越界写别拍内容。")}
    try:
        return await _rewrite_beat(
            provider=provider, llm=llm, prompts=prompts, emit=emit, doc=doc,
            materials=materials, beat_text=beat_text, prev_text=prev_text,
            next_text=next_text, issues=[issue], meter=meter)
    except _RoundFailed:
        return ""


async def _revise_by_beat(*, provider, llm, prompts, emit, doc, materials,
                          text: str, spans: list[list[int]],
                          remaining: list[dict],
                          meter: UsageMeter | None = None) -> tuple[str, list[list[int]]] | None:
    """只重写出问题的那几拍（每拍一次调用），其余原文一字不动（seed 1100-1151）。

    定位：拿意见里的 `quote` 去正文里找（`locate_for_target` 放宽定位），落在哪一拍
    （`beat_index_at`，半开口径 `s<=pos<e`）就改哪拍。定位不到/全失败返回 None，
    调用方退回整章。
    """
    targets: dict[int, list[dict]] = {}
    for item in remaining:
        found = locate_for_target(text, item.get("quote") or "")
        if found is None:
            continue
        idx = beat_index_at(spans, found[0])
        if idx is None:
            continue
        targets.setdefault(idx, []).append(item)
    if not targets:
        log.info("按拍修复：没有意见能定位到具体节拍，退回整章/上报")
        return None
    picked = sorted(targets)[:MAX_BEAT_REWRITES]
    if len(targets) > len(picked):
        log.info("按拍修复：%d 拍有问题，本轮只改前 %d 拍（其余留给下一轮/上报）",
                 len(targets), len(picked))
    out, span_state = text, [list(s) for s in spans]
    changed: list[int] = []
    for idx in picked:
        s, e = span_state[idx]
        beat_text = out[s:e]
        new_beat = await _rewrite_beat(
            provider=provider, llm=llm, prompts=prompts, emit=emit, doc=doc,
            materials=materials, beat_text=beat_text,
            prev_text=out[max(0, s - 600):s], next_text=out[e:e + 400],
            issues=targets[idx], meter=meter)
        # 截断/敷衍防护：空稿或明显过短就保留原拍
        if not new_beat.strip() or len(new_beat) < len(beat_text) * KEEP_BEAT_FACTOR:
            log.warning("按拍修复：第 %d 拍改写稿异常（%d 字 vs 原 %d 字），保留原拍",
                        idx + 1, len(new_beat), len(beat_text))
            continue
        out, span_state = splice_with_spans(out, span_state, s, e, new_beat)
        changed.append(idx)
    if not changed:
        log.info("按拍修复：没有一拍改写成功，退回整章/上报")
        return None
    log.info("按拍修复：重写 %d 拍（%s），共 %d 字",
             len(changed), "、".join(f"第{i + 1}拍" for i in changed), len(out))
    return out, span_state


async def _revise_whole(*, provider, llm, prompts, doc, materials,
                        text: str, issues: list[dict], target_words: int,
                        meter: UsageMeter | None = None) -> tuple[str, None]:
    """整章重写（task.draft_revise，std/0.7 流式；seed 1171-1206）。

    max_chars 照 seed `_revise_whole`：`_stream_llm` 未传上限（None，靠 max_tokens 封顶）。
    截断防护分两档：常规（outline 等）新稿 <70% 保留原版；**length_over 压缩**（P41）
    保留下限换成目标 ×0.85——真压缩必然远短于原稿（12000→4800 只剩 40%），按原稿 70%
    判会把一切有效压缩误判成截断。整章重写 ⇒ 逐拍区间作废（返回 None，调用方/writing.py 置）。
    """
    tier, temp, mt = WRITING_ROUTING["task.draft_revise"]
    prompt = prompts.render(
        "task.draft_revise",
        **build_revise_vars(materials, issues, detect(text), text))
    new, use, reason = await stream_collected(
        llm, model=_model("task.draft_revise", provider, tier), temperature=temp, max_tokens=mt,
        system=_system(prompts), prompt=prompt, max_chars=None)
    if meter is not None:
        meter.add(use)   # usage 入账
    if reason:
        raise _RoundFailed(reason)
    if new and text:
        if any(str(i.get("type")) == "length_over" for i in issues):
            floor = int(target_words * LENGTH_SHORT_FACTOR)
            # N3：floor 之外补句末标点判据——非空截断流按成功上交（client 只对空聚合
            # 抛 starved），残稿 ≥floor 也不能采纳（半句话的章不能成定稿）。
            if len(new) < floor or not ends_sentence(new):
                log.warning("压缩稿不可用（%d 字，floor %d，句末收尾=%s），保留原稿",
                            len(new), floor, ends_sentence(new))
                new = text
        elif not is_keep_whole(new, text):
            log.warning("修正稿疑似被截断（%d 字 < 原稿 %d 字的 70%%），保留原稿",
                        len(new), len(text))
            new = text
    return new or text, None


async def _recheck(*, provider, llm, prompts, doc, materials, text: str,
                   spans, target_words: int,
                   meter: UsageMeter | None = None) -> tuple[str, list | None, list[dict]]:
    """复审一轮（task.draft_review 重跑全章）→ (定点置换后正文, spans, 全量 issues)。

    seed `_review` 同款：normalize → apply_replace_issues（零 LLM 定点置换）→ 字数护栏
    （length 只上报不门禁）；issues 全量（含 report-only）供快照与下一轮 blocking 过滤。
    """
    tier, temp, mt = WRITING_ROUTING["task.draft_review"]
    prompt = prompts.render("task.draft_review",
                            **build_review_vars(materials, doc.seq, text))
    data, use, reason = await stream_structured(
        llm, model=_model("task.draft_review", provider, tier), temperature=temp,
        max_tokens=max(mt, resolve_max_tokens(len(prompt))),
        prompt=prompt, extract=_extract_obj)
    if meter is not None:
        meter.add(use)   # usage 入账
    if reason:
        raise _RoundFailed(reason)
    llm_issues = normalize_issues((data or {}).get("issues"))
    fixed, fixed_spans, issues = apply_replace_issues(text, spans, llm_issues)
    words = count_words(fixed)
    if words < int(target_words * LENGTH_SHORT_FACTOR):
        issues = list(issues) + [_length_issue(True, words, target_words)]
    # P45：复审**不再**重新生成 length_over——长度由 writing.py ③.5 按拍压缩 + ⑥.5
    # 审批门收口，不进 revise 回路（杜绝「⑤ 整章压缩 + 新压缩循环」双重压缩）。
    # 手工构造/旧快照里的 length_over 仍走 _revise_round 的 N1 整章压缩档（防御性保留）。
    return fixed, fixed_spans, issues


async def _revise_round(*, provider, llm, prompts, emit, doc, materials,
                        body: str, spans, blocking: list[dict], target_words: int,
                        meter: UsageMeter | None = None
                        ) -> tuple[str, list | None]:
    """单轮三级修正（seed `_revise` 1066-1098）：返回 (新正文, 新区间|None)。

    ① 零 LLM 定点替换（replace 就地改）→ ② 能定位到拍 → 按拍重写 → ③ 剩余 outline 类
    （结构性）→ 整章重写；定位不到且非结构 → 不动正文、issue 留在台账。
    """
    fixed, spans2, remaining = apply_replace_issues(body, spans, blocking)
    if not remaining:
        return fixed, spans2
    # N1（2026-11-24 缺陷复审）：remaining 含 length_over 时**整章压缩优先**——按拍重写
    # early return 会把压缩挤出本轮（复审后计数不降、正文未变短 → 收敛守卫判停），
    # MAX_REVISE 轮可全耗在按拍上、_revise_whole 永不可达 → ⑦ 终检 over_length 判死。
    # 压缩是整章行为（按拍重写减不了总量），其余意见随整章重写一并送修。
    if any(str(i.get("type")) == "length_over" for i in remaining):
        return await _revise_whole(provider=provider, llm=llm, prompts=prompts,
                                   doc=doc, materials=materials, text=fixed,
                                   issues=remaining, target_words=target_words,
                                   meter=meter)
    if spans2:
        scoped = await _revise_by_beat(
            provider=provider, llm=llm, prompts=prompts, emit=emit, doc=doc,
            materials=materials, text=fixed, spans=spans2, remaining=remaining,
            meter=meter)
        if scoped is not None:
            return scoped
    if any(str(i.get("type")) in FULL_REWRITE_TYPES for i in remaining):
        return await _revise_whole(provider=provider, llm=llm, prompts=prompts,
                                   doc=doc, materials=materials, text=fixed,
                                   issues=remaining, target_words=target_words,
                                   meter=meter)
    log.info("按拍修复：%d 条意见定位不到节拍且非结构性，本轮不改写（如实上报）",
             len(remaining))
    return fixed, spans2


# ---------------------------------------------------------------- 对外接口

async def revise_until_converged(*, store: ProjectStore, llm: OpenAICompatClient,
                                 prompts: PromptLoader, settings, emit, doc: ChapterDoc,
                                 materials: dict, body: str, spans, blocking: list[dict],
                                 issues: list[dict], target_words: int,
                                 meter: UsageMeter | None = None,
                                 ) -> tuple[str, list | None, int, list, list]:
    """按审核意见**反复修到收敛**（seed `revise_until_converged` 1480-1536）。

    停止条件（任一命中即停）：① 无逻辑类问题；② 本轮 blocking 计数未**严格减少**
    （seed `_route_after_review` 567-580：再修也是白改——整章重写会洗牌全文、问题反而变多）；
    ③ 到达 MAX_REVISE；④ 本轮正文没变化（改不动了，省调用）。全程 best 跟踪，
    返回 (新正文, 新 spans|None, revise_count, 复审后 blocking, 复审后 issues)。

    失败处置：任一轮 LLM 调用失败 → 该轮放弃、保留本轮前正文（绝不让裸 reason 穿透到
    writing.py 的观测层）；持久化（write_chapter/快照）一律归 writing.py，本函数不落盘。

    ``meter`` 可选（P5 usage 入账）：各 LLM 子调用的 usage 记进计量器；None=不记账，
    行为与返回形状（5 元组）与从前逐字相同。
    """
    provider = settings.providers.get(settings.default_provider) if settings else None
    if provider is None or not blocking:
        return body, spans, 0, blocking, issues
    _LAST_PROVIDER[0] = provider
    _LAST_SETTINGS[0] = settings  # P57：deaify 的 writing_provider 解析取这里

    best_body, best_spans = body, spans
    best_blocking: list[dict] = list(blocking)
    best_issues: list[dict] = list(issues)
    best_count = len(blocking)
    cur_body, cur_spans, cur_blocking = body, spans, list(blocking)
    revise_count = 0
    for round_no in range(MAX_REVISE):
        pre_body, pre_spans, pre_blocking = cur_body, cur_spans, cur_blocking
        try:
            new_body, new_spans = await _revise_round(
                provider=provider, llm=llm, prompts=prompts, emit=emit, doc=doc,
                materials=materials, body=pre_body, spans=pre_spans,
                blocking=pre_blocking, target_words=target_words, meter=meter)
        except Exception as exc:  # noqa: BLE001 - 每轮保最佳稿不拖垮调用方
            log.warning("修正第 %d 轮改写失败（%s: %s），保留当前最佳稿",
                        round_no + 1, type(exc).__name__, exc)
            break
        changed = new_body != pre_body
        if changed:
            # P60：改写成功先收下，复审失败不得把已改好的拍整体回滚成原稿（-5 第1/3章事故）。
            best_body, best_spans = new_body, new_spans
            cur_body, cur_spans = new_body, new_spans
            revise_count += 1
        try:
            new_body, new_spans, re_issues = await _recheck(
                provider=provider, llm=llm, prompts=prompts, doc=doc,
                materials=materials, text=cur_body, spans=cur_spans,
                target_words=target_words, meter=meter)
        except Exception as exc:  # noqa: BLE001
            log.warning("修正第 %d 轮复审失败（%s: %s），保留本轮改写稿，遗留意见待复核",
                        round_no + 1, type(exc).__name__, exc)
            break
        if not changed:
            revise_count += 1
        re_blocking = [i for i in re_issues
                       if i.get("type") not in REPORT_ONLY_TYPES]
        cnt = len(re_blocking)
        # P41：length_over（超硬顶）压缩途中计数不降是正常的（一条压一条）——只要正文
        # **严格变短**就收下继续压（12000→6000→4800），否则收敛守卫第一轮就停在半路，
        # 永远到不了硬顶以内。其余类型维持「计数未严格减少即停」原语义。
        shorter = (cnt == best_count and cnt > 0
                   and any(i.get("type") == "length_over" for i in cur_blocking)
                   and len(new_body) < len(best_body))
        if cnt < best_count or shorter:
            best_body, best_spans = new_body, new_spans
            best_blocking, best_issues = re_blocking, re_issues
            best_count = cnt
            cur_body, cur_spans, cur_blocking = new_body, new_spans, re_blocking
        else:
            best_body, best_spans = pre_body, pre_spans
            cur_body, cur_spans, cur_blocking = pre_body, pre_spans, pre_blocking
            log.info("修正第 %d 轮问题数未严格减少（%d → %d），停止",
                     round_no + 1, best_count, cnt)
            break
        if best_count == 0 or not changed:
            break
    out_body, out_spans = normalize_edges(best_body, best_spans)
    log.info("修正收敛：共 %d 轮，剩余逻辑类问题 %d 条", revise_count, best_count)
    return out_body, out_spans, revise_count, best_blocking, best_issues


def _merge_review_quotes(targets: list[FlavorHit], quotes: list[str],
                         text: str) -> list[FlavorHit]:
    """把**审核判出的 ai_flavor 引文**并入定点名单（定位得到、且不在名单里的才加）。

    定位用 ``locate_quote``（精确 + 折叠两级，**不做模糊匹配**）——定位不到就跳过
    （引文可能是模型**改写**过的，或正文已被零 LLM 置换过 → 宁可不改）。
    """
    if not quotes:
        return targets
    from harness.text import locate_quote

    out = list(targets)
    seen = {(h.start, h.end) for h in out}
    for quote in quotes:
        q = (quote or "").strip()
        if not q:
            continue
        pos = locate_quote(text, q)
        if pos is None:
            continue
        start, end = pos
        if (start, end) in seen:
            continue
        seen.add((start, end))
        out.append(FlavorHit(
            rule="审核判出 AI 味", weight=0.0, quote=text[start:end],
            analysis="审核模型判定此处有 AI 味（确定性检测未命中）",
            fix="改写得自然些，去掉套路化的表达",
            score_only=False, start=start, end=end))
    return out


_STRUCT_INSTRUCTION = (
    "本轮为**叙事结构局部修复**：只改写被点名的结构问题区间（如旁白说教/对白哲学化、"
    "章末顿悟或空泛预告收尾、因果过顺无阻力）。删掉替作者总结道理的旁白，让对白回到眼前利害；"
    "章末落在具体未决事件或动作上，不点破主题、不空喊预告。允许直接命名情绪，"
    "禁止连续两个通用微表情/生理反应；改动必须守住区间边界，区间外一个字不动。"
)


def _edits_mapping(edits: object) -> dict[int, str]:
    """结构化 edits → {1-based index: replacement}；只收合法项。"""
    out: dict[int, str] = {}
    for item in edits if isinstance(edits, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get("index"))
        except (TypeError, ValueError):
            continue
        repl = item.get("replacement")
        if idx >= 1 and isinstance(repl, str):
            out[idx] = repl
    return out


def _span_brief(text: str, spans: list[tuple[int, int]], targets: list[FlavorHit]) -> str:
    """按 EDIT 区间编号汇总命中目标——多个命中合并进同一区间时，清单编号仍与 `EDIT_i` 一一对应。"""
    blocks: list[str] = []
    for i, (s, e) in enumerate(spans, 1):
        inside = [h for h in targets if h.start < e and h.end > s]
        if not inside:
            continue
        items = [line.split(". ", 1)[-1] for line in flavor_brief(text, inside).splitlines()]
        blocks.append(f"{i}. " + "\n   · ".join(items))
    return "\n".join(blocks)


def _preserve_note(preserve_quotes: list[str]) -> str:
    if not preserve_quotes:
        return ""
    lines = "\n".join(f"· {q}" for q in preserve_quotes)
    return f"\n【好句白名单】以下句子已写得自然、有角色味，落在区间内也请原样保留，勿顺稿改动：\n{lines}"


async def _candidate_accepted(*, store: ProjectStore, prompts: PromptLoader,
                              settings, best_text: str, cand_text: str,
                              best_score: float, changed_chars: int,
                              large_edit: bool, cast_cards: str,
                              meter: UsageMeter | None, max_words: int | None) -> tuple[bool, float]:
    """Spot-Fix 2.0 防自伤采纳门：事实锚点 → 句长 CV → 章长带 → 正则分 → 跨模型双盲裁判。"""
    lost = lost_anchors(best_text, cand_text, store)
    if lost:
        log.info("去味候选丢失事实锚点 %s，拒收", sorted(lost)[:5])
        return False, best_score
    if is_flattened(best_text, cand_text):
        log.info("去味候选句长 CV 扁平化（文风被磨平），拒收")
        return False, best_score
    if not check_length_band(count_words(best_text), count_words(cand_text), max_words=max_words):
        log.info("去味候选整章字数越界（%d → %d，硬顶 %s），拒收",
                 count_words(best_text), count_words(cand_text), max_words)
        return False, best_score
    new_score = detect(cand_text).score
    if new_score > best_score + DEAIFY_SCORE_EPS:
        log.info("去味候选分数变差（%.1f → %.1f），拒收", best_score, new_score)
        return False, best_score
    if settings is not None and (large_edit or changed_chars >= 80):
        from harness.world_variation import pick_judge_config

        skip = getattr(settings, "writing_provider", "") or getattr(settings, "default_provider", "")
        if pick_judge_config(settings, exclude=skip) is not None:
            ok = await judge_deslop_candidate(
                settings=settings, prompts=prompts, orig_text=best_text,
                cand_text=cand_text, cast_cards=cast_cards, large_edit=large_edit, meter=meter)
            if not ok:
                log.info("去味候选未通过跨模型双盲裁判，保留原稿")
                return False, best_score
        else:
            log.warning("无可用异构评审 provider（排除 %s），跳过双盲裁判，仅按确定性护栏采纳", skip)
    return True, new_score


async def deaify_if_needed(*, store: ProjectStore, llm: OpenAICompatClient,
                           prompts: PromptLoader, emit, doc: ChapterDoc,
                           report: FlavorReport,
                           flavor_quotes: list[str] | None = None,
                           structural_quotes: list[str] | None = None,
                           preserve_quotes: list[str] | None = None,
                           settings=None,
                           meter: UsageMeter | None = None,
                           max_words: int | None = None) -> bool:
    """去 AI 味 Spot-Fix 2.0（P62-P0）：表层区间定点（≤DEAIFY_ROUNDS 轮）+ 叙事结构段界修复（≤1 轮）。

    **触发 = report.serious 或 审核/味检引文（flavor_quotes）或 结构引文（structural_quotes）**。
    已废除 `task.draft_deaify` 整章流式重写兜底——所有改动均通过 `<<<EDIT_i>>>` 区间拼接，
    区间外逐字节保留；候选须过共享字数预算 [-12%, +8%]（整章 88%–115% 且不超 max_words）、
    事实锚点 Diff、句长 CV 扁平化检查；大改动/结构修复另过跨模型去名双盲 A/B 裁判。
    """
    if settings is not None:
        _LAST_SETTINGS[0] = settings
    draft = doc.body or ""
    if not draft.strip():
        return False
    extra_quotes = [q for q in (flavor_quotes or []) if (q or "").strip()]
    struct_quotes = [q for q in (structural_quotes or []) if (q or "").strip()]
    protected = [q.strip() for q in (preserve_quotes or []) if (q or "").strip()][:5]
    if not report.serious and not extra_quotes and not struct_quotes:
        return False
    style_guide = project_style_body(store)
    provider = _LAST_PROVIDER[0]
    if provider is None:
        provider = getattr(llm, "_provider", None)
    if provider is None:
        log.warning("deaify：无 provider 可用（settings/client 均未提供），跳过")
        return False
    preserve_note = _preserve_note(protected)
    try:
        cast_cards = cast_cards_block(store, [c["name"] for c in store.list_characters()])
    except Exception:  # noqa: BLE001 - 角色卡缺失不阻断去味
        cast_cards = ""

    best_text, best_score = draft, report.score
    emit("draft_progress", {"seq": doc.seq, "beat": 0, "chars": len(best_text),
                            "phase": "deaify"})
    tier, temp, mt = WRITING_ROUTING["task.draft_deaify_edits"]

    async def _run_span_round(text: str, score: float, spans: list[tuple[int, int]],
                              brief: str, instruction: str, *,
                              force_large: bool) -> tuple[str, float, bool]:
        marked = render_marked_text(text, spans)
        prompt = prompts.render(
            "task.draft_deaify_edits",
            **build_deaify_edits_vars(brief, marked_text=marked, instruction=instruction,
                                      style_guide=style_guide, store=store))
        data, use, reason = await complete_structured(
            llm, model=_model("task.draft_deaify_edits", provider, tier), temperature=temp,
            max_tokens=max(mt, resolve_max_tokens(len(prompt))),
            prompt=prompt, extract=_extract_obj)
        if meter is not None:
            meter.add(use)
        if reason:
            log.warning("定点去味调用失败（%s），保留上一版", reason)
            return text, score, False
        repls = _edits_mapping((data or {}).get("edits"))
        spliced, why = splice_marked_edits(text, spans, repls)
        if spliced is None or spliced == text:
            log.info("定点去味未采纳（%s）", why or "无改动")
            return text, score, False
        changed_chars = sum(abs(len(r) - (spans[i - 1][1] - spans[i - 1][0]))
                            for i, r in repls.items() if 1 <= i <= len(spans))
        large = force_large or changed_chars > len(text) * 0.30
        ok, new_score = await _candidate_accepted(
            store=store, prompts=prompts, settings=settings, best_text=text, cand_text=spliced,
            best_score=score, changed_chars=changed_chars, large_edit=large,
            cast_cards=cast_cards, meter=meter, max_words=max_words)
        if not ok:
            return text, score, False
        emit("draft_progress", {"seq": doc.seq, "beat": 0, "chars": len(spliced),
                                "phase": "deaify"})
        return spliced, new_score, True

    # ① 表层定点：句界扩展 + 近距合并（≤8 区间/轮）
    targeted_changed = False
    for round_no in range(DEAIFY_ROUNDS):
        targets = detect(best_text).targets(20)
        targets = _merge_review_quotes(targets, extra_quotes, best_text)
        if not targets:
            break
        spans = merge_spans(
            [expand_to_sentences(best_text, h.start, h.end) for h in targets],
            gap=40, max_spans=8)
        brief = _span_brief(best_text, spans, targets)
        new_text, new_score, changed = await _run_span_round(
            best_text, best_score, spans, brief,
            _DEFAULT_SURFACE_INSTRUCTION + preserve_note, force_large=False)
        if not changed:
            break
        best_text, best_score = new_text, new_score
        targeted_changed = True

    # ② 叙事结构修复：段界扩展（≤2 区间，贴近章末时覆盖结尾段块），强制大改双盲复评
    if struct_quotes or (report.serious and not targeted_changed):
        hits = _merge_review_quotes([], struct_quotes, best_text)
        if not hits and not struct_quotes:
            hits = detect(best_text).targets(8)
        raw_spans = [expand_to_paragraphs(best_text, h.start, h.end) for h in hits[:2]]
        spans = []
        for s, e in raw_spans:
            if e >= len(best_text) - 400 and s > 0:
                prev_nl = best_text.rfind("\n", 0, max(0, s - 1))
                s = prev_nl + 1 if prev_nl >= 0 else 0
            spans.append((s, e))
        spans = merge_spans(spans, gap=0, max_spans=2)
        if spans:
            brief = "\n".join(
                f"{i}. 【叙事结构】{best_text[s:e][:120]}\n   处理：{_STRUCT_INSTRUCTION}"
                for i, (s, e) in enumerate(spans, 1))
            best_text, best_score, _ = await _run_span_round(
                best_text, best_score, spans, brief,
                _STRUCT_INSTRUCTION + preserve_note, force_large=True)

    if best_text != draft:
        doc.body = best_text
        doc.meta.pop("beat_spans", None)   # 任何去味改写都使逐拍区间失效
        return True
    return False
