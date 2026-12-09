"""OpenAI 兼容 LLM 客户端测试（Review Focus 4：think 剥离/空内容/超时分类/llm.log）。"""
import json

import httpx
import pytest

from harness.config import ProviderConfig
from harness.llm.client import CompletionUsage, LLMError, OpenAICompatClient


def sse_body(*chunks, usage=None, finish="stop"):
    """流式 mock 只此形态：SSE 线格 `data: {json}\n\n` + 收尾 `data: [DONE]\n\n`。

    complete() 的 JSON body mock 不适用流式路径——SDK 1.79 只在流式路径解析 SSE；
    每行一个 chunk payload，usage 走独立末 chunk（choices 为空），finish chunk 带 finish_reason。
    """
    payloads = [{"choices": [{"delta": {"content": c}}], "model": "m",
                 "object": "chat.completion.chunk", "created": 0} for c in chunks]
    payloads.append({"choices": [{"delta": {}, "finish_reason": finish}],
                     "model": "m", "object": "chat.completion.chunk", "created": 0})
    if usage is not None:
        payloads.append({"choices": [], "usage": usage})
    return "".join(f"data: {json.dumps(p, ensure_ascii=False)}\n\n" for p in payloads) \
        + "data: [DONE]\n\n"


def sse_response(body: str) -> httpx.Response:
    return httpx.Response(200, content=body,
                          headers={"Content-Type": "text/event-stream"})


def make_client(handler, log_path=None):
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport, base_url="https://api.test")
    return OpenAICompatClient(
        ProviderConfig(base_url="https://api.test", api_key="k",
                       lite="m", standard="m", pro="m"),
        http_client=http, log_path=log_path)


async def test_complete_returns_content():
    def handler(req):
        return httpx.Response(200, json={"choices": [{"message": {"content": "你好"}, "finish_reason": "stop"}]})
    r = await make_client(handler).complete([{"role": "user", "content": "hi"}], model="m")
    assert r.text == "你好"


async def test_complete_returns_usage():
    def handler(req):
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "你好"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 6, "total_tokens": 17},
        })
    r = await make_client(handler).complete([{"role": "user", "content": "hi"}], model="m")
    assert r.text == "你好"
    assert r.usage is not None
    assert r.usage.prompt_tokens == 11 and r.usage.completion_tokens == 6


async def test_complete_usage_none_when_absent():
    def handler(req):
        return httpx.Response(200, json={"choices": [{"message": {"content": "你好"}, "finish_reason": "stop"}]})
    r = await make_client(handler).complete([{"role": "user", "content": "hi"}], model="m")
    assert r.text == "你好"
    assert r.usage is None


async def test_complete_returns_finish_reason():
    """P55：finish_reason 挂在 Completion 上返回。截断（length）但内容非空（典型：被
    max_tokens 截断的半个 JSON）时调用方需要据此区分「模型乱说话」vs「预算截断」——
    agent loop 的 parse 失败观测靠它定症，不用再猜。"""
    def handler(req):
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "{\"thought\": \"…\", \"ac"},
                         "finish_reason": "length"}]})
    r = await make_client(handler).complete([{"role": "user", "content": "hi"}], model="m")
    assert r.text                        # 非空：截断的半个 JSON 也带回来
    assert r.finish_reason == "length"


async def test_complete_finish_reason_none_when_absent():
    """网关未回 finish_reason（旧代理）→ 字段 None，不炸。"""
    def handler(req):
        return httpx.Response(200, json={"choices": [{"message": {"content": "你好"}}]})
    r = await make_client(handler).complete([{"role": "user", "content": "hi"}], model="m")
    assert r.finish_reason is None


async def test_stream_strips_think():
    def handler(req):
        chunks = ['{"choices":[{"delta":{"content":"<think>推理"}}],"model":"m","object":"chat.completion.chunk","created":0}',
                  '{"choices":[{"delta":{"content":"过程</think>正文"}}],"model":"m","object":"chat.completion.chunk","created":0}']
        body = "".join(f"data: {c}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, content=body,
                              headers={"Content-Type": "text/event-stream"})
    parts = [p async for p in make_client(handler).stream_text([{"role": "user", "content": "hi"}], model="m")]
    assert "".join(parts) == "正文"


async def test_empty_content_raises_transient_false():
    def handler(req):
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}, "finish_reason": "stop"}]})
    with pytest.raises(LLMError) as ei:
        await make_client(handler).complete([{"role": "user", "content": "hi"}], model="m")
    assert ei.value.kind == "empty"


async def test_starved_at_max_tokens_kind():
    def handler(req):
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}, "finish_reason": "length"}]})
    with pytest.raises(LLMError) as ei:
        await make_client(handler).complete([{"role": "user", "content": "hi"}], model="m")
    assert ei.value.kind == "starved" and ei.value.transient is True


@pytest.mark.parametrize("finish", ["content_filter", None])
async def test_empty_content_odd_finish_reason_is_empty_not_api(finish):
    """空内容 + 非 stop/length 的 finish_reason（如 content_filter / None）此前判 kind="api"
    ——complete_structured 的扩额阶梯只重试 starved/empty，api 一次即败且语义骗人
    （并非 API 错误，DeepSeek-flash 实测会偶发空响应）。应判 empty 进阶梯重试。"""
    def handler(req):
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}, "finish_reason": finish}]})
    with pytest.raises(LLMError) as ei:
        await make_client(handler).complete([{"role": "user", "content": "hi"}], model="m")
    assert ei.value.kind == "empty"


async def test_timeout_is_transient():
    async def run():
        def handler(req):
            raise httpx.ReadTimeout("boom")
        with pytest.raises(LLMError) as ei:
            await make_client(handler).complete([{"role": "user", "content": "hi"}], model="m")
        assert ei.value.transient is True
        assert ei.value.kind == "timeout"
    await run()


async def test_llm_log_appended(tmp_path):
    log = tmp_path / "llm.log"
    async def run():
        def handler(req):
            return httpx.Response(200, json={"choices": [{"message": {"content": "x"}, "finish_reason": "stop"}]})
        await make_client(handler, log_path=log).complete([{"role": "user", "content": "hi"}], model="m")
    await run()
    line = json.loads(log.read_text(encoding="utf-8").strip())
    assert line["model"] == "m" and line["finish_reason"] == "stop" and "duration_s" in line


async def test_stream_completion_collects_usage():
    bodies = []

    def handler(req):
        bodies.append(json.loads(req.content))
        return sse_response(sse_body("床前", "明月", "光",
                                     usage={"prompt_tokens": 11, "completion_tokens": 6,
                                            "total_tokens": 17}))
    r = await make_client(handler).stream_completion([{"role": "user", "content": "hi"}], model="m")
    assert r.text == "床前明月光"
    assert r.usage == CompletionUsage(prompt_tokens=11, completion_tokens=6)
    # include_usage 经 stream_options 上送（usage 记账的开关）
    assert bodies[0]["stream_options"] == {"include_usage": True}


async def test_stream_completion_usage_none_when_absent():
    def handler(req):
        return sse_response(sse_body("只有正文"))
    r = await make_client(handler).stream_completion([{"role": "user", "content": "hi"}], model="m")
    assert r.text == "只有正文"
    assert r.usage is None


async def test_stream_completion_empty_raises():
    def handler(req):
        return sse_response(sse_body())  # 零 content chunk：聚合为空
    with pytest.raises(LLMError) as ei:
        await make_client(handler).stream_completion([{"role": "user", "content": "hi"}], model="m")
    assert ei.value.kind == "empty"


async def test_aclose_closes_underlying_client():
    client = make_client(lambda req: httpx.Response(200, json={
        "choices": [{"message": {"content": "x"}, "finish_reason": "stop"}]}))
    await client.aclose()
    # 关闭后复用响亮失败：httpx 的 closed RuntimeError 经 SDK 包成连接错，
    # 再被 _reraise 归到瞬时类 LLMError（复用即失败，绝不静默成功）
    with pytest.raises(LLMError):
        await client.complete([{"role": "user", "content": "hi"}], model="m")


async def test_async_context_manager_closes_on_exit():
    def handler(req):
        return httpx.Response(200, json={"choices": [{"message": {"content": "x"}, "finish_reason": "stop"}]})

    async with make_client(handler) as client:
        assert client.provider.lite == "m"  # provider 只读暴露：工具层按档位取模型名
        r = await client.complete([{"role": "user", "content": "hi"}], model="m")
        assert r.text == "x"
    with pytest.raises(LLMError):
        await client.complete([{"role": "user", "content": "hi"}], model="m")


@pytest.mark.parametrize("chunks", [
    [],  # 网关干净关流：零 content chunk、零 finish chunk
    [('{"choices":[{"delta":{},"finish_reason":"content_filter"}],'
      '"model":"m","object":"chat.completion.chunk","created":0}')],
])
async def test_stream_empty_odd_finish_is_empty_not_api(chunks):
    """T3：流式空聚合 + 非 stop/length 收尾（无 finish chunk / content_filter）→
    kind="empty"（对齐 P40 非流式口径）——此前判 "api"：非流式会扩额重试一次，
    流式（写作链全走流式）直接 api 硬败，分类语义还骗人（并无 API 错误）。"""
    def handler(req):
        body = "".join(f"data: {c}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, content=body,
                              headers={"Content-Type": "text/event-stream"})
    with pytest.raises(LLMError) as ei:
        await make_client(handler).stream_completion(
            [{"role": "user", "content": "hi"}], model="m")
    assert ei.value.kind == "empty"


# ------------------------------------------------------------------ tier_provider 路由（2026-11-25 用户拍板）

import asyncio  # 本片段函数体内 asyncio.run(aclose) 用（同步测试）；异步测试直接 await


def _tier_cfgs():
    a = ProviderConfig(base_url="https://api.a.test/v1", api_key="ka",
                       lite="a-lite", standard="a-std", pro="a-pro")
    b = ProviderConfig(base_url="https://api.b.test/v1", api_key="kb",
                       lite="b-lite", standard="b-std", pro="b-pro")
    return a, b


def _tier_mock(calls):
    def handler(req):
        calls.append(req.url.host)
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "x"}, "finish_reason": "stop"}]})
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler),
                             base_url="https://api.a.test/v1")
    return http


def test_tier_providers_facade_exposes_per_tier_model_names():
    """client.provider 门面：lite/standard/pro 逐档取**映射 provider** 的模型名——
    全仓 `llm.provider.<tier>` 取模型名的调用点零改动继续工作。"""
    a, b = _tier_cfgs()
    calls = []
    llm = OpenAICompatClient(a, tier_providers={"lite": a, "standard": a, "pro": b},
                             http_client=_tier_mock(calls))
    assert llm.provider.lite == "a-lite"
    assert llm.provider.standard == "a-std"
    assert llm.provider.pro == "b-pro"          # pro 档取 B 家的模型名
    asyncio.run(llm.aclose())


def test_tier_providers_route_models_to_own_endpoint():
    """不同档位的模型名路由到各自的 base_url——没注入共享 client 时每端点独立 client。"""
    a, b = _tier_cfgs()
    llm = OpenAICompatClient(a, tier_providers={"lite": a, "standard": a, "pro": b})
    try:
        c_pro = llm._client_for("b-pro")
        c_std = llm._client_for("a-std")
        assert "api.b.test" in str(c_pro.base_url)
        assert "api.a.test" in str(c_std.base_url)
        assert c_pro is not c_std
        assert llm._client_for("b-pro") is c_pro      # 同模型名复用同一 client
    finally:
        asyncio.run(llm.aclose())


def test_extra_providers_fill_routes_tier_mapping_wins():
    """P57：extra_providers 把全量 providers 的模型名补进路由表——tier_provider 全档
    指 minimax 时，writing_provider 切出的别家模型名也能命中自家端点（2026-12-09
    生产实锤：deepseek-flash 未命中路由打到 MiniMax 端点吃 400 unknown model）。
    同名冲突时 tier_providers 映射优先（setdefault）。"""
    a, b = _tier_cfgs()
    c = ProviderConfig(base_url="https://api.c.test/v1", api_key="k",
                       lite="c-lite", standard="deepseek-flash", pro="c-pro")
    llm = OpenAICompatClient(a, tier_providers={"lite": a, "standard": a, "pro": b},
                             extra_providers=[c])
    try:
        c_ds = llm._client_for("deepseek-flash")
        assert "api.c.test" in str(c_ds.base_url)      # 命中 C 端点，不再回落主 client
        # tier 映射优先：把 c.standard 改成与 b.pro 同名 → 仍走 B
        c2 = type(c)(base_url="https://api.c.test/v1", api_key="k",
                     lite="c-lite", standard="b-pro", pro="c-pro")
        llm2 = OpenAICompatClient(a, tier_providers={"lite": a, "standard": a, "pro": b},
                                  extra_providers=[c2])
        assert "api.b.test" in str(llm2._client_for("b-pro").base_url)
        asyncio.run(llm2.aclose())
    finally:
        asyncio.run(llm.aclose())


def test_tier_providers_shared_injected_client_never_reroutes():
    """注入 http_client（测试/共享连接池）模式：路由不炸、始终用主 client。"""
    a, b = _tier_cfgs()
    calls = []
    llm = OpenAICompatClient(a, tier_providers={"lite": a, "standard": a, "pro": b},
                             http_client=_tier_mock(calls))
    assert llm._client_for("b-pro") is llm._client_for("a-std")
    asyncio.run(llm.aclose())


def test_route_miss_fails_loud_instead_of_silent_fallback():
    """2026-12-10 用户裁定：路由未命中**响亮失败**，禁止静默回落主端点。

    静默回落曾把「deepseek-flash 未注册路由表」包装成 MiniMax 网关 400（排查误导）；
    更险的是主端点若恰好同名可用 → 无声用错模型出文且日志不可见。未注册 = 配置/代码
    错误，必须在第一次调用即以人话暴露。注入共享 client 的测试模式不受影响。"""
    a, b = _tier_cfgs()
    llm = OpenAICompatClient(a, tier_providers={"lite": a, "standard": a, "pro": b})
    try:
        with pytest.raises(LLMError, match="未在任何 provider 注册"):
            llm._client_for("no-such-model")
    finally:
        asyncio.run(llm.aclose())


async def test_tier_providers_call_smoke():
    """冒烟：双 provider 映射下普通调用照常成功（共享注入 client 的回归网）。"""
    a, b = _tier_cfgs()
    calls = []
    llm = OpenAICompatClient(a, tier_providers={"lite": a, "standard": a, "pro": b},
                             http_client=_tier_mock(calls))
    try:
        r = await llm.complete([{"role": "user", "content": "hi"}], model="b-pro")
        assert r.text == "x"
        assert calls == ["api.a.test"]            # 注入模式统一走主 client（MockTransport 无分端点）
    finally:
        await llm.aclose()
