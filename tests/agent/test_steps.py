"""步决策解析 + 观察截断（任务 7，契约见计划附录 C.1）。"""

import pytest

from harness.agent import StepDecision, StepParseError, parse_step, trim_observation  # noqa: F401
from harness.run.constants import OBS_MAX


def test_tool_calls_take_priority():
    r = {"tool_calls": [{"name": "plan_arcs", "arguments": "{}"}], "content": '{"action":"finish"}'}
    d = parse_step(r)
    assert d.action == "plan_arcs"


def test_json_text_fallback_extracts_first_object():
    d = parse_step({"content": "我想想。{\"thought\": \"t\", \"say\": \"你好\", \"action\": \"ask_user\", \"args\": {\"q\": 1}} 后面废话"})
    assert d.action == "ask_user" and d.say == "你好"


def test_both_protocols_fail_raises():
    with pytest.raises(StepParseError):
        parse_step({"content": "完全不是 JSON"})


def test_b22_parallel_actions_in_content_parses_first_action():
    """B22：提示词示例的 content JSON {"thought":..., "actions":[...]} 不再被 parse_step 拒掉——
    取首个 action 作为步决策（供 run 循环记账/过白名单门），完整数组仍由 _parallel_calls 消费。"""
    content = ('{"thought": "先摸清现状", "say": "看卡和设定", "actions": ['
               '{"action": "get_character", "args": {"name": "陆沉舟"}}, '
               '{"action": "list_world", "args": {}}]}')
    d = parse_step({"content": content})
    assert d.action == "get_character"
    assert d.args == {"name": "陆沉舟"}
    assert d.say == "看卡和设定"


def test_trim_one_pass_no_while_loop():
    long_line = "字" * 5000
    out = trim_observation("\n".join([long_line, "短行", long_line]))  # noqa: FLY002
    assert len(out) <= OBS_MAX
    # 压过 80 字批后含短行原文
    assert "短行" in out


def test_json_scan_linear_many_unmatched_braces():
    # 回归：大量未匹配 '{' 不得触发 O(n²) 重扫冻死循环（截断响应事故同类）
    with pytest.raises(StepParseError):
        parse_step({"content": "{" * 2000 + "x"})


def test_trim_hard_batch_presses_longest_lines_to_80():
    # 8 行 × 240 字批后 = 1927 > 1000，触发硬批档：最长行压到 80，一遍即止
    out = trim_observation("\n".join(["字" * 300] * 8), max_len=1000)
    kept = out.split("\n")
    assert len(out) <= 1000
    assert max(map(len, kept)) <= 240
    assert min(map(len, kept)) == 80  # 最长行已被压到硬批限


def test_malformed_tool_calls_falls_back_to_content():
    r = {
        "tool_calls": [{"name": "broken", "arguments": "{not json"}],
        "content": '{"thought": "t", "action": "finish"}',
    }
    d = parse_step(r)
    assert d.action == "finish"


def test_malformed_tool_calls_and_bad_content_raises():
    r = {"tool_calls": [{"name": "broken", "arguments": "{oops"}], "content": "完全不是 JSON"}
    with pytest.raises(StepParseError):
        parse_step(r)


# ------------------------------------------------------------------ R6（2026-11-24 缺陷复审）

def test_parse_step_non_str_tool_name_falls_back_to_content():
    """R6：畸形网关回的 tool_call.name 非 str（None/数字）→ 必须落 content 协议，
    不得把非 str action 交给 loop（loop 里 decision.action.strip() 会 AttributeError 崩 run）。"""
    resp = {
        "tool_calls": [{"name": None, "arguments": "{}"}],
        "content": '{"thought": "t", "action": "write_chapter", "args": {"seq": 1}}',
    }
    d = parse_step(resp)
    assert d.action == "write_chapter" and isinstance(d.action, str)


def test_parse_step_non_str_tool_name_no_content_raises():
    """name 非 str 且 content 也没有可解析决策 → StepParseError（不是放行畸形 action）。"""
    import pytest

    from harness.agent.steps import StepParseError

    with pytest.raises(StepParseError):
        parse_step({"tool_calls": [{"name": 123, "arguments": "{}"}]})
