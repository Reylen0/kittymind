import json
import logging
import re
import time
from abc import ABC, abstractmethod
from typing import ClassVar

from .llm_json import parse_tool_arguments
from .llm_response import LLMResponse, StreamEvent
from .llm_trace import get_llm_trace_log, trace_level
from ..config import cfg

logger = logging.getLogger(__name__)

_V1_SUFFIX_RE = re.compile(r"/v1/?$")


def _anthropic_base_url(base_url: str | None) -> str | None:
    """把 OpenAI 惯例的 base_url（末尾带 `/v1`）转成 Anthropic SDK 能用的形式。

    两家 SDK 对 base_url 的约定不同：OpenAI SDK 端点是不带版本号的
    `/chat/completions`，所以 `/v1` 必须写在 base_url 里；Anthropic SDK
    端点自带版本号（硬编码 `/v1/messages`），base_url 不该再带 `/v1`，
    否则拼成 `/v1/v1/messages` 直接 404/400。项目里主模型只有一份
    LLM_BASE_URL，用户按网关文档（通常是 OpenAI 惯例，形如 `.../v1`）填一次，
    换 Claude/GPT 模型不应该还要来回改这一项，所以这里剥掉多余的尾部 `/v1`。
    """
    if not base_url:
        return base_url
    return _V1_SUFFIX_RE.sub("", base_url) or None


class BaseLLMAdapter(ABC):
    def __init__(self, model: str, api_key: str, base_url: str, timeout: int = 60):
        self.model = model
        self.api_key = api_key
        self.base_url = base_url
        self.timeout = timeout
        self._client = None
        self._async_client = None

    @abstractmethod
    def _create_client(self): pass

    def _create_async_client(self):
        raise NotImplementedError

    @abstractmethod
    def invoke(self, messages: list[dict], **kwargs) -> LLMResponse: pass

    async def async_stream_with_tools(self, messages: list[dict], tools: list[dict] | None = None, **kwargs):
        raise NotImplementedError

    # ── 留档辅助（默认 on_error，见 llm_trace.get_llm_trace_log） ──

    def _trace(self, *, request: dict, response: dict | None = None,
               error: str | None = None, t0: float) -> None:
        """写一条 LLM 调用留档。request 已由调用方构造，不含 api_key。"""
        trace = get_llm_trace_log()
        if trace is None:
            return
        if trace_level() == "on_error" and error is None:
            return  # 这次调用成功，on_error 级别下不留档
        trace.record(
            model=self.model,
            base_url=self.base_url or "",
            stream=request.get("_stream", False),
            request={k: v for k, v in request.items() if k != "_stream"},
            response=response,
            error=error,
            duration_ms=int((time.monotonic() - t0) * 1000),
        )


class OpenAIAdapter(BaseLLMAdapter):
    """OpenAI 兼容接口适配器（DeepSeek/Qwen/Kimi/智谱/Ollama 等）"""

    def _create_client(self):
        from openai import OpenAI
        return OpenAI(api_key=self.api_key, base_url=self.base_url, timeout=self.timeout)

    def _create_async_client(self):
        from openai import AsyncOpenAI
        return AsyncOpenAI(api_key=self.api_key, base_url=self.base_url, timeout=self.timeout)

    def invoke(self, messages: list[dict], tools: list[dict] | None = None, **kwargs) -> LLMResponse:
        if not self._client:
            self._client = self._create_client()
        t0 = time.monotonic()
        req_kwargs = {"model": self.model, "messages": messages}
        if tools:
            req_kwargs["tools"] = tools
        req_kwargs.update(kwargs)
        try:
            resp = self._client.chat.completions.create(**req_kwargs)
        except Exception as e:
            self._trace(request=req_kwargs, error=f"{type(e).__name__}: {e}", t0=t0)
            raise
        msg = resp.choices[0].message
        tool_calls = []
        if msg.tool_calls:
            for tc in msg.tool_calls:
                tool_calls.append({
                    "id": tc.id, "type": tc.type,
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments}
                })
        self._trace(
            request=req_kwargs,
            response={"content": msg.content, "tool_calls": tool_calls},
            t0=t0,
        )
        return LLMResponse(
            content=msg.content, tool_calls=tool_calls,
            finish_reason=resp.choices[0].finish_reason,
        )

    async def async_stream_with_tools(
        self, messages: list[dict], tools: list[dict] | None = None, **kwargs
    ):
        if not self._async_client:
            self._async_client = self._create_async_client()

        create_kwargs = {
            "model": self.model, "messages": messages, "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            create_kwargs["tools"] = tools
        create_kwargs.update(kwargs)

        tool_calls_buf: dict[int, dict] = {}
        usage_snapshot: dict | None = None

        t0 = time.monotonic()
        try:
            response = await self._async_client.chat.completions.create(**create_kwargs)
        except Exception as e:
            self._trace(request={**create_kwargs, "_stream": True},
                        error=f"{type(e).__name__}: {e}", t0=t0)
            raise
        try:
            async for chunk in response:
                if chunk.usage is not None:
                    usage_snapshot = {
                        "prompt_tokens": chunk.usage.prompt_tokens,
                        "completion_tokens": chunk.usage.completion_tokens,
                        "total_tokens": chunk.usage.total_tokens,
                    }
                if not chunk.choices:
                    continue

                delta = chunk.choices[0].delta

                if delta.content:
                    yield StreamEvent(type='text_delta', delta=delta.content)

                if delta.tool_calls:
                    for tc in delta.tool_calls:
                        idx = tc.index
                        if idx not in tool_calls_buf:
                            tool_calls_buf[idx] = {
                                "id": "", "type": "function",
                                "function": {"name": "", "arguments": ""},
                            }
                        # id / name 按协议只在首个 chunk 出现一次，只有 arguments 真正分片
                        # 流式传输——有些网关（如多通道代理）会在每个 chunk 都重复回传完整
                        # id，用 += 累加会把同一个 id 拼接 N 次，拼出一个巨长的 call_id。
                        if tc.id and not tool_calls_buf[idx]["id"]:
                            tool_calls_buf[idx]["id"] = tc.id
                        if tc.function:
                            if tc.function.name and not tool_calls_buf[idx]["function"]["name"]:
                                tool_calls_buf[idx]["function"]["name"] = tc.function.name
                            if tc.function.arguments:
                                tool_calls_buf[idx]["function"]["arguments"] += tc.function.arguments
        except Exception as e:
            self._trace(request={**create_kwargs, "_stream": True},
                        error=f"{type(e).__name__}: {e}", t0=t0)
            raise

        if tool_calls_buf:
            for tc in tool_calls_buf.values():
                if not tc["function"]["arguments"]:
                    tc["function"]["arguments"] = "{}"
            yield StreamEvent(type='tool_calls_done', tool_calls=list(tool_calls_buf.values()))

        if usage_snapshot:
            yield StreamEvent(type='usage', usage=usage_snapshot)

        self._trace(
            request={**create_kwargs, "_stream": True},
            response={"tool_calls": list(tool_calls_buf.values()), "usage": usage_snapshot},
            t0=t0,
        )


class AnthropicAdapter(BaseLLMAdapter):
    """Anthropic API 适配器（claude-* 模型）。

    base_url 指向 Anthropic 兼容端点（直连 https://api.anthropic.com 或兼容代理）。
    内部将 OpenAI 格式消息/工具模式转换为 Anthropic 格式；响应转回内部 OpenAI 格式。
    """

    def _create_client(self):
        import anthropic
        return anthropic.Anthropic(
            api_key=self.api_key,
            base_url=_anthropic_base_url(self.base_url),
            timeout=float(self.timeout),
        )

    def _create_async_client(self):
        import anthropic
        return anthropic.AsyncAnthropic(
            api_key=self.api_key,
            base_url=_anthropic_base_url(self.base_url),
            timeout=float(self.timeout),
        )

    # ── 提示词缓存断点 ────────────────────────────────────────────
    #
    # Anthropic 缓存需显式在 content block 上打 cache_control，不像 OpenAI
    # 兼容端点那样按前缀自动缓存。断点越靠后，覆盖的可复用前缀越长：
    #   tools（工具定义几乎不变）→ system（含记忆召回段，会话内冻结）→
    #   messages 最后一条（标准的多轮对话增量缓存写法：本轮标记的前缀，
    #   下一轮连同新增内容一起复用）。三处共 3 个断点，未超过 API 上限 4。

    # 类级共享常量：只读，永不 mutate（ClassVar 同时表达该意图）
    _CACHE_CONTROL: ClassVar[dict] = {"type": "ephemeral"}

    @classmethod
    def _mark_cache_breakpoint(cls, block: dict) -> dict:
        return {**block, "cache_control": cls._CACHE_CONTROL}

    @classmethod
    def _add_cache_breakpoint(cls, messages: list[dict]) -> list[dict]:
        """在最后一条消息末尾追加缓存断点，使其之前的完整历史可被复用。"""
        if not messages:
            return messages
        content = messages[-1]["content"]
        if isinstance(content, str):
            if not content:
                return messages
            content = [{"type": "text", "text": content}]
        elif not content:
            return messages
        else:
            content = list(content)
        content[-1] = cls._mark_cache_breakpoint(content[-1])
        messages[-1] = {**messages[-1], "content": content}
        return messages

    # ── 格式转换：消息 ─────────────────────────────────────────────

    @staticmethod
    def _to_anthropic_messages(messages: list[dict]) -> list[dict]:
        """OpenAI 格式消息 → Anthropic 格式（跳过 system，合并连续 tool 结果）。"""
        result: list[dict] = []
        for msg in messages:
            role = msg["role"]
            if role == "system":
                continue

            if role == "tool":
                # tool 消息 → user 消息中的 tool_result 块
                block = {
                    "type": "tool_result",
                    "tool_use_id": msg.get("tool_call_id", ""),
                    "content": msg.get("content") or "",
                }
                # 连续多条 tool 结果合并到同一 user 消息（Anthropic 要求角色交替）
                if result and result[-1]["role"] == "user" and isinstance(result[-1]["content"], list):
                    result[-1]["content"].append(block)
                else:
                    result.append({"role": "user", "content": [block]})

            elif role == "assistant" and msg.get("tool_calls"):
                # assistant 带工具调用 → content 列表（text + tool_use）
                content: list = []
                if msg.get("content"):
                    content.append({"type": "text", "text": msg["content"]})
                for tc in msg["tool_calls"]:
                    raw_args = tc["function"].get("arguments", "{}")
                    args, args_error = parse_tool_arguments(raw_args)
                    if args_error is not None:
                        # 这里只重建历史消息、不执行调用，Anthropic 的 tool_use.input
                        # 必须是对象，所以仍回退成 {}；但必须留痕，否则模型会在
                        # 「自己上次调用的输入是空的」这种错误上下文里继续推理。
                        logger.warning(
                            "重建历史工具调用时参数解析失败（%s）：%s | 原文：%s",
                            tc["function"].get("name", "?"), args_error,
                            str(raw_args)[:200],
                        )
                        args = {}
                    content.append({
                        "type": "tool_use",
                        "id": tc["id"],
                        "name": tc["function"]["name"],
                        "input": args,
                    })
                result.append({"role": "assistant", "content": content})

            else:
                result.append({"role": role, "content": msg.get("content") or ""})

        return result

    # ── 格式转换：工具 ─────────────────────────────────────────────

    @staticmethod
    def _to_anthropic_tools(tools: list[dict] | None) -> list[dict] | None:
        """OpenAI function schema → Anthropic tool schema。"""
        if not tools:
            return None
        result = []
        for t in tools:
            if t.get("type") == "function" and "function" in t:
                f = t["function"]
                result.append({
                    "name": f["name"],
                    "description": f.get("description", ""),
                    "input_schema": f.get("parameters", {}),
                })
            else:
                result.append(t)
        if result:
            result[-1] = AnthropicAdapter._mark_cache_breakpoint(result[-1])
        return result or None

    # ── 构建请求参数 ────────────────────────────────────────────────

    def _make_params(
        self,
        messages: list[dict],
        tools: list[dict] | None,
        kwargs: dict,
    ) -> dict:
        kwargs.pop("temperature", None)  # Anthropic Claude 不接受 temperature 参数
        params: dict = {
            "model": self.model,
            "messages": self._add_cache_breakpoint(self._to_anthropic_messages(messages)),
            "max_tokens": kwargs.pop("max_tokens", cfg.LLM_MAX_TOKENS),
        }
        params.update(kwargs)
        # 合并全部 system 消息（按原顺序）：内部会用独立 system 消息承载记忆召回段
        system_parts = [
            m.get("content") for m in messages
            if m.get("role") == "system" and m.get("content")
        ]
        if system_parts:
            params["system"] = [
                self._mark_cache_breakpoint({"type": "text", "text": "\n\n".join(system_parts)})
            ]
        ant_tools = self._to_anthropic_tools(tools)
        if ant_tools:
            params["tools"] = ant_tools
        return params

    # ── 用量：缓存命中时 prompt token 拆成三段 ──────────────────────

    @staticmethod
    def _prompt_tokens_from_usage(usage) -> int:
        """Anthropic 的 prompt token 在启用 cache_control 后拆成三段、互不重叠"""
        return (
            (usage.input_tokens or 0)
            + (getattr(usage, "cache_creation_input_tokens", 0) or 0)
            + (getattr(usage, "cache_read_input_tokens", 0) or 0)
        )

    # ── 响应转换：tool_use 块 → 内部格式 ──────────────────────────

    @staticmethod
    def _parse_content_blocks(content_blocks) -> tuple[str | None, list[dict]]:
        """从 Anthropic content 块中提取文本和工具调用（内部 OpenAI 格式）。"""
        text = None
        tool_calls = []
        for block in content_blocks:
            if block.type == "text":
                text = block.text
            elif block.type == "tool_use":
                tool_calls.append({
                    "id": block.id,
                    "type": "function",
                    "function": {
                        "name": block.name,
                        "arguments": json.dumps(block.input),
                    },
                })
        return text, tool_calls

    # ── 公共接口 ───────────────────────────────────────────────────

    def invoke(self, messages: list[dict], tools: list[dict] | None = None, **kwargs) -> LLMResponse:
        if not self._client:
            self._client = self._create_client()
        params = self._make_params(messages, tools, kwargs)
        t0 = time.monotonic()
        try:
            resp = self._client.messages.create(**params)
        except Exception as e:
            self._trace(request=params, error=f"{type(e).__name__}: {e}", t0=t0)
            raise
        text, tool_calls = self._parse_content_blocks(resp.content)
        self._trace(
            request=params,
            response={
                "content": text, "tool_calls": tool_calls,
                "usage": {
                    "prompt_tokens": self._prompt_tokens_from_usage(resp.usage),
                    "completion_tokens": resp.usage.output_tokens,
                },
            },
            t0=t0,
        )
        return LLMResponse(content=text, tool_calls=tool_calls, finish_reason=resp.stop_reason)

    async def async_stream_with_tools(
        self, messages: list[dict], tools: list[dict] | None = None, **kwargs
    ):
        if not self._async_client:
            self._async_client = self._create_async_client()
        params = self._make_params(messages, tools, kwargs)

        tool_calls_buf: dict[int, dict] = {}
        input_tokens = 0
        output_tokens = 0

        t0 = time.monotonic()
        try:
            stream = await self._async_client.messages.create(**params, stream=True)
        except Exception as e:
            self._trace(request={**params, "_stream": True},
                        error=f"{type(e).__name__}: {e}", t0=t0)
            raise
        try:
            async for event in stream:
                etype = event.type
                if etype == "message_start":
                    input_tokens = self._prompt_tokens_from_usage(event.message.usage)
                elif etype == "content_block_start":
                    cb = event.content_block
                    if cb.type == "tool_use":
                        tool_calls_buf[event.index] = {
                            "id": cb.id, "name": cb.name, "input_parts": [],
                        }
                elif etype == "content_block_delta":
                    delta = event.delta
                    if delta.type == "text_delta":
                        yield StreamEvent(type="text_delta", delta=delta.text)
                    elif delta.type == "input_json_delta" and event.index in tool_calls_buf:
                        tool_calls_buf[event.index]["input_parts"].append(delta.partial_json)
                elif etype == "message_delta":
                    output_tokens = event.usage.output_tokens
        except Exception as e:
            self._trace(request={**params, "_stream": True},
                        error=f"{type(e).__name__}: {e}", t0=t0)
            raise

        if tool_calls_buf:
            yield StreamEvent(type="tool_calls_done", tool_calls=[
                {
                    "id": buf["id"], "type": "function",
                    "function": {
                        "name": buf["name"],
                        "arguments": "".join(buf["input_parts"]) or "{}",
                    },
                }
                for _, buf in sorted(tool_calls_buf.items())
            ])

        yield StreamEvent(type="usage", usage={
            "prompt_tokens": input_tokens,
            "completion_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        })

        self._trace(
            request={**params, "_stream": True},
            response={
                "tool_calls": [
                    {"id": buf["id"], "name": buf["name"],
                     "arguments": "".join(buf["input_parts"]) or "{}"}
                    for _, buf in sorted(tool_calls_buf.items())
                ],
                "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
            },
            t0=t0,
        )


def create_adapter(model: str, api_key: str, base_url: str, timeout: int) -> BaseLLMAdapter:
    """根据模型名称自动选择适配器：claude-* / anthropic.* → AnthropicAdapter，其余 → OpenAIAdapter。"""
    if model.startswith(("claude-", "anthropic.")):
        return AnthropicAdapter(model, api_key, base_url, timeout)
    return OpenAIAdapter(model, api_key, base_url, timeout)
