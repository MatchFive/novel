"""P62-P0 去味确定性护栏与跨模型双盲裁判原语。

替代旧「整章重写兜底 + 正则分单门」：
- 区间原语：句界/段界扩展、近距合并、`<<<EDIT_i>>>` 标记渲染、带共享字数预算与
  接缝/引号校验的拼接（区间外逐字节保留）；
- 防自伤护栏：事实锚点 Diff（数字+量词归一化、角色名与别名）、句长变异系数 CV
  扁平化检测、整章字数带（默认 88%–115%，且不超 max_words）；
- 跨模型双盲裁判：排除写作 provider 选评审，随机 A/B 顺序，大段改写交换复评。
"""
from __future__ import annotations

import logging
import re
import secrets
from statistics import pstdev

from harness.config import Settings
from harness.llm.client import OpenAICompatClient
from harness.llm.policy import resolve_max_tokens
from harness.prompts.loader import PromptLoader
from harness.store.project import ProjectStore
from harness.text import quote_defect
from harness.tools.base import UsageMeter, complete_structured, extract_json
from harness.world_variation import pick_judge_config
from harness.writing.context import build_deslop_judge_vars
from harness.writing.flavor import _SENTENCE, _TRIM
from harness.writing.pure import WRITING_ROUTING

log = logging.getLogger("writing.deslop")

__all__ = [
    "check_length_band",
    "expand_to_paragraphs",
    "expand_to_sentences",
    "extract_fact_anchors",
    "is_flattened",
    "judge_deslop_candidate",
    "lost_anchors",
    "merge_spans",
    "render_marked_text",
    "sentence_length_cv",
    "splice_marked_edits",
]

_SENT_END = "。！？!?…\n"
_SENT_PUNCT = "。！？!?…"
_CLOSE_QUOTE = "”」』\""
# 硬事实量词（钱粮/时间/年龄/人数/车次/章数）；剔除「次/把」避免「活一次/拉了一把」动量补语误报
_UNITS = "天户石升两文岁箱车年月日人个章"
_NUM_RE = re.compile(
    rf"第?(?:[0-9]+(?:\.[0-9]+)?|[一二两三四五六七八九十百千万零]{{1,5}})\s*[{_UNITS}]"
    rf"|第?[0-9]+(?:\.[0-9]+)?"
)
_ALIAS_SPLIT = re.compile(r"[,，、/;；\s]+")

_CN_DIGIT = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
             "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNIT = {"十": 10, "百": 100, "千": 1000, "万": 10000}


def _cn_to_int(token: str) -> int | None:
    """中文整数（含 十二/二十/三百零五/三万）→ int；解析失败返回 None。"""
    token = token.lstrip("第")
    if token.isdigit():
        return int(token)
    total, section = 0, 0
    for ch in token:
        if ch in _CN_DIGIT:
            section = section * 10 + _CN_DIGIT[ch]
        elif ch in _CN_UNIT:
            unit = _CN_UNIT[ch]
            if unit == 10000:
                total = (total + max(section, 1)) * unit
                section = 0
            else:
                section = (max(section, 1) if section < 10 else section) * unit
                total += section
                section = 0
        else:
            return None
    return total + section


def _normalize_anchor(raw: str) -> str | None:
    raw = re.sub(r"\s+", "", raw)
    m = re.match(rf"^(第?)([0-9]+(?:\.[0-9]+)?|[一二两三四五六七八九十百千万零]{{1,5}})([{_UNITS}])?$", raw)
    if not m:
        return None
    _ordinal, num_s, unit = m.groups()
    # 「三万两」中「两」既在数字表又在量词表：尾部无后续量词时按量词「两」处理
    if not unit and num_s.endswith("两") and len(num_s) > 1:
        unit, num_s = "两", num_s[:-1]
    num = _cn_to_int(num_s)
    if num is None:
        return None
    return f"{num}{unit or ''}"


# ------------------------------------------------------------------ 区间原语

def expand_to_sentences(text: str, start: int, end: int) -> tuple[int, int]:
    """把 [start, end) 扩展到完整句边界（含紧邻句末标点后的右引号）。"""
    n = len(text)
    s, e = max(0, min(start, n)), max(0, min(end, n))
    while s > 0 and text[s - 1] not in _SENT_END:
        s -= 1
    while e < n and text[e] not in _SENT_END:
        e += 1
    if e < n and text[e] in _SENT_PUNCT:
        e += 1
    while e < n and text[e] in _CLOSE_QUOTE:
        e += 1
    return s, e


def expand_to_paragraphs(text: str, start: int, end: int) -> tuple[int, int]:
    """把 [start, end) 扩展到完整自然段边界。"""
    n = len(text)
    s, e = max(0, min(start, n)), max(0, min(end, n))
    while s > 0 and text[s - 1] != "\n":
        s -= 1
    while s < n and text[s] == "\n":
        s += 1
    while e < n and text[e] != "\n":
        e += 1
    return s, e


def merge_spans(spans: list[tuple[int, int]], *, gap: int = 40,
                max_spans: int = 8) -> list[tuple[int, int]]:
    """排序并合并间距 ≤gap 的区间，最多保留 max_spans 个（防碎片化微编辑）。"""
    ordered = sorted((s, e) for s, e in spans if e > s)
    out: list[tuple[int, int]] = []
    for s, e in ordered:
        if out and s - out[-1][1] <= gap:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out[:max(1, max_spans)]


def render_marked_text(text: str, spans: list[tuple[int, int]]) -> str:
    """把区间渲染为 <<<EDIT_i>>>…<<<END_i>>>（仅供模型阅读，拼接仍用原始坐标）。"""
    parts: list[str] = []
    pos = 0
    for i, (s, e) in enumerate(spans, 1):
        parts.append(text[pos:s])
        parts.append(f"<<<EDIT_{i}>>>\n{text[s:e]}\n<<<END_{i}>>>")
        pos = e
    parts.append(text[pos:])
    return "".join(parts)


def _seam_defect(before: str, repl: str, after: str) -> str | None:
    """检查拼接处是否把相邻短句复读了一遍（去标点后比较接缝两侧 ≥8 字重叠）。"""
    left_norm = _TRIM.sub("", before + repl)
    right_norm = _TRIM.sub("", after)
    for k in range(min(len(left_norm), len(right_norm)), 7, -1):
        if left_norm.endswith(right_norm[:k]):
            return "接缝处与下一句重复"
    left_only = _TRIM.sub("", before)
    repl_norm = _TRIM.sub("", repl)
    for k in range(min(len(left_only), len(repl_norm)), 7, -1):
        if repl_norm.startswith(left_only[-k:]):
            return "接缝处与上一句重复"
    return None


def splice_marked_edits(text: str, spans: list[tuple[int, int]],
                        replacements: dict[int, str], *,
                        budget_low: float = 0.88, budget_high: float = 1.08
                        ) -> tuple[str | None, str | None]:
    """按 1-based index 从后往前替换；空串表示删除该区间，未返回的编号保留原文。

    返回 ``(new_text, None)`` 或 ``(None, reason)``。区间外正文逐字节保留。
    共享字数预算：被改区间原长合计 ≥80 字时卡 ``[budget_low, budget_high]``，
    否则允许 ±16 字绝对浮动（防短区间被 12% 比例误杀）。
    """
    active: list[tuple[int, int, str]] = []
    for idx, repl in replacements.items():
        if not isinstance(idx, int) or not (1 <= idx <= len(spans)):
            continue
        if not isinstance(repl, str):
            continue
        s, e = spans[idx - 1]
        if not (0 <= s <= e <= len(text)) or repl == text[s:e]:
            continue
        active.append((s, e, repl))
    if not active:
        return None, "无有效改动"
    orig_total = sum(e - s for s, e, _ in active)
    new_total = sum(len(r) for _, _, r in active)
    if orig_total >= 80:
        low, high = orig_total * budget_low, orig_total * budget_high
    else:
        low, high = max(0, orig_total - 16), orig_total + 16
    if not (low <= new_total <= high):
        return None, f"区间合计字数超预算（{orig_total} → {new_total}）"

    # 惰性导入断环已下沉至 harness.text.quote_defect
    out = text
    # 接缝与引号校验：每步基于当前 out 计算，任何一处不合格即整体拒收
    for s, e, repl in sorted(active, key=lambda t: t[0], reverse=True):
        defect = quote_defect(text, out[:s] + repl + out[e:], repl)
        if defect:
            return None, defect
        seam = _seam_defect(out[:s], repl, out[e:])
        if seam:
            return None, seam
        out = out[:s] + repl + out[e:]
    return out, None


# ------------------------------------------------------------------ 统计与事实护栏

def sentence_length_cv(text: str) -> float | None:
    """句实义长度变异系数（pstdev/mean）；实义句 <4 句返回 None。"""
    lens = [len(_TRIM.sub("", m.group())) for m in _SENTENCE.finditer(text or "")]
    lens = [length for length in lens if length > 0]
    if len(lens) < 4:
        return None
    mean = sum(lens) / len(lens)
    return pstdev(lens) / mean if mean > 0 else None


def is_flattened(orig: str, new: str, *, min_orig_cv: float = 0.35,
                 drop_ratio: float = 0.70) -> bool:
    """原稿句长有起伏（CV ≥ min_orig_cv）而改稿 CV 降幅超过 (1 - drop_ratio) 判扁平化。"""
    ocv = sentence_length_cv(orig)
    if ocv is None or ocv < min_orig_cv:
        return False
    ncv = sentence_length_cv(new)
    if ncv is None:
        return False
    return ncv < ocv * drop_ratio


def extract_fact_anchors(text: str, store: ProjectStore | None = None) -> set[str]:
    """提取事实锚点：归一化「数字+量词」（如 30000两 / 7年）+ 角色卡姓名与别名。"""
    anchors = {norm for m in _NUM_RE.finditer(text or "") if (norm := _normalize_anchor(m.group()))}
    if store is not None:
        try:
            cards = store.list_characters()
        except OSError:
            cards = []
        for card in cards:
            name = str(card.get("name") or "").strip()
            if len(name) >= 2 and name in (text or ""):
                anchors.add(name)
            for alias in card.get("aliases") or []:
                for piece in _ALIAS_SPLIT.split(str(alias)):
                    piece = piece.strip()
                    if len(piece) >= 2 and piece in (text or ""):
                        anchors.add(piece)
    return anchors


def lost_anchors(orig: str, new: str, store: ProjectStore | None = None) -> set[str]:
    """原稿有、改稿丢失的事实锚点（人名/别名被替换为他人时也会检出）。"""
    return extract_fact_anchors(orig, store) - extract_fact_anchors(new, store)


def check_length_band(orig_words: int, new_words: int, *,
                      max_words: int | None = None,
                      low: float = 0.88, high: float = 1.15) -> bool:
    """整章字数带：默认 [0.88×原字数, 1.15×原字数]，且不超过 max_words 硬顶。"""
    if orig_words <= 0:
        return new_words >= 0 and (max_words is None or new_words <= max_words)
    if new_words < orig_words * low or new_words > orig_words * high:
        return False
    return max_words is None or new_words <= max_words


# ------------------------------------------------------------------ 跨模型双盲裁判

def _extract_verdict(text: str) -> dict | None:
    value = extract_json(text)
    return value if isinstance(value, dict) else None


async def _judge_once(llm: OpenAICompatClient, model: str, prompts: PromptLoader, *,
                      seg1: str, seg2: str, cast_cards: str,
                      cand_is_first: bool, meter: UsageMeter | None) -> bool:
    _tier, temp, mt = WRITING_ROUTING["task.deslop_judge"]
    prompt = prompts.render("task.deslop_judge", **build_deslop_judge_vars(
        text_a=seg1, text_b=seg2, cast_cards=cast_cards))
    data, use, reason = await complete_structured(
        llm, model=model, temperature=temp,
        max_tokens=max(mt, resolve_max_tokens(len(prompt))),
        prompt=prompt, extract=_extract_verdict)
    if meter is not None:
        meter.add(use)
    if reason or not isinstance(data, dict):
        log.info("deslop 裁判调用失败（%s），保守拒收", reason or "bad_payload")
        return False
    drift = data.get("fact_drift")
    if isinstance(drift, str) and drift.strip():
        return False
    if isinstance(drift, list) and any(str(d).strip() for d in drift):
        log.info("deslop 裁判检出事实漂移：%s", drift)
        return False
    winner = str(data.get("winner") or "").strip().upper()
    if winner not in ("A", "B"):
        return False
    return (winner == "A") if cand_is_first else (winner == "B")


async def judge_deslop_candidate(*, settings: Settings, prompts: PromptLoader,
                                 orig_text: str, cand_text: str,
                                 cast_cards: str = "", large_edit: bool = False,
                                 meter: UsageMeter | None = None) -> bool:
    """跨模型去名双盲 A/B 裁判：异构 provider 评审，大段改写交换顺序复评。

    - 排除 ``settings.writing_provider``（未配写作 provider 时排除门面）选评审；
      无第二 provider 或调用异常 → False（保守保留原稿，绝不拿写作模型自评）。
    - 普通编辑随机 A/B 单轮；``large_edit=True`` 追加一轮交换顺序复评，双胜才采纳。
    """
    if not (orig_text or "").strip() or orig_text == cand_text:
        return False
    skip = getattr(settings, "writing_provider", "") or getattr(settings, "default_provider", "")
    cfg = pick_judge_config(settings, exclude=skip)
    if cfg is None:
        log.info("deslop 裁判无独立 provider（排除 %s），保守拒收", skip)
        return False
    model = cfg.pro or cfg.standard
    if not model:
        return False
    client = None
    try:
        client = OpenAICompatClient(cfg, extra_providers=[cfg])
        cand_first = bool(secrets.randbelow(2))
        passes = 2 if large_edit else 1
        for p in range(passes):
            first = cand_first if p % 2 == 0 else not cand_first
            seg1, seg2 = (cand_text, orig_text) if first else (orig_text, cand_text)
            if not await _judge_once(client, model, prompts, seg1=seg1, seg2=seg2,
                                     cast_cards=cast_cards, cand_is_first=first, meter=meter):
                return False
        return True
    except Exception as exc:  # noqa: BLE001 - 裁判故障（含跨循环连接池 RuntimeError）绝不穿透写作链
        log.warning("deslop 裁判异常（%s），保守拒收", type(exc).__name__)
        return False
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception as exc:  # noqa: BLE001 - 关闭连接失败不影响裁决结果
                log.debug("deslop 裁判 client 关闭异常：%s", type(exc).__name__)
