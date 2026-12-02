"""网络类工具调用的瞬时错误重试（web_search 各后端 / web_extract 共用）。

与 core/llm.py 的 _is_transient/_retry_delay 同一套哲学，但服务对象不同：
LLM 调用层重试的是"模型 API 请求"，这里重试的是工具内部发出的网络 I/O（联网
搜索、网页正文抓取）。关键设计点：

  - 重试发生在工具/后端内部，对模型和对话历史不可见——模型只看到最终一条
    结果，不会因为"偷偷重试了几次"被 guardrails 的同参数连续失败检测误判成
    在瞎重试（那套机制是用来防模型手动重试失控的，不该和这里的传输层自愈
    重试混在一起）。
  - 只重试网络层/超时/连接失败/429/5xx 这类瞬时错误；4xx（除 429）、协议
    错误、内容类型不符等确定性错误直接抛出，重试它们只会原样失败 N 次，
    白白拖长响应时间。
  - 仅用于幂等请求（GET / 这里的只读搜索 POST）——有副作用的网络调用重试前
    必须先确认幂等，否则"超时但服务端其实已处理成功"重试一次就等于操作
    执行了两次。
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from typing import TypeVar

import httpx

from ..config import cfg

logger = logging.getLogger(__name__)

T = TypeVar("T")

_TRANSIENT_STATUS = frozenset({429})


def is_transient_http_error(e: Exception) -> bool:
    """超时 / 连接失败 / 429 / 5xx 视为瞬时；其余（4xx 等业务错误）不是。

    httpx 异常层级：TimeoutException（各种超时）、NetworkError（ConnectError/
    ReadError/WriteError/CloseError）都属于传输层瞬时失败；HTTPStatusError 只有在
    429/5xx 时才算瞬时；其余 4xx（400/401/403/404…）重试也不会变。
    """
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        return code in _TRANSIENT_STATUS or code >= 500
    return isinstance(e, (httpx.TimeoutException, httpx.NetworkError))


def retry_delay(attempt: int) -> float:
    """指数退避 + 抖动：第 n 次重试（attempt 从 0 计）等待 base*2**n ~ base*2**(n+1)。"""
    base = cfg.TOOL_NETWORK_RETRY_BASE_DELAY
    return base * (2 ** attempt) + random.uniform(0, base)


def call_with_retry(func: Callable[[], T], *, label: str = "") -> T:
    """同步调用 func()，遇瞬时 httpx 错误按配置重试；重试耗尽后原样抛出原异常。

    `label` 仅用于日志（如后端名/URL），不影响重试判断。
    """
    attempt = 0
    while True:
        try:
            return func()
        except Exception as e:
            if is_transient_http_error(e) and attempt < cfg.TOOL_NETWORK_RETRY_MAX_ATTEMPTS:
                delay = retry_delay(attempt)
                attempt += 1
                logger.warning(
                    "网络请求遇到瞬时错误%s，%.1fs 后重试（第 %d/%d 次）：%s",
                    f"（{label}）" if label else "", delay,
                    attempt, cfg.TOOL_NETWORK_RETRY_MAX_ATTEMPTS, e,
                )
                time.sleep(delay)
                continue
            raise
