"""网络类工具瞬时错误重试的特征测试（无真实网络请求）。

核心主张：
  - 只重试超时 / 连接失败 / 429 / 5xx；4xx 业务错误不重试；
  - 非 httpx 异常（如内容类型不符的 WebExtractError）原样上抛，不重试；
  - 重试次数耗尽后原样抛出最后一次的异常。
"""

import httpx
import pytest

from kittymind.config import cfg
from kittymind.common.net_retry import call_with_retry, is_transient_http_error


@pytest.fixture(autouse=True)
def _tiny_retry_delay(monkeypatch):
    """统一把退避基础延迟降到几乎为 0，不然重试测试会真的睡几秒。"""
    monkeypatch.setattr(cfg, "TOOL_NETWORK_RETRY_BASE_DELAY", 0.001)
    monkeypatch.setattr(cfg, "TOOL_NETWORK_RETRY_MAX_ATTEMPTS", 2)


def _request() -> httpx.Request:
    return httpx.Request("GET", "https://example.com")


def _status_error(code: int) -> httpx.HTTPStatusError:
    resp = httpx.Response(code, request=_request())
    return httpx.HTTPStatusError(f"HTTP {code}", request=_request(), response=resp)


# ── 分类 ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("code", [429, 500, 502, 503])
def test_status_errors_classified_transient(code):
    assert is_transient_http_error(_status_error(code)) is True


@pytest.mark.parametrize("code", [400, 401, 403, 404, 422])
def test_status_errors_classified_not_transient(code):
    assert is_transient_http_error(_status_error(code)) is False


@pytest.mark.parametrize("exc", [
    httpx.ConnectTimeout("t"),
    httpx.ReadTimeout("t"),
    httpx.PoolTimeout("t"),
    httpx.ConnectError("c"),
    httpx.ReadError("r"),
])
def test_network_and_timeout_errors_classified_transient(exc):
    assert is_transient_http_error(exc) is True


def test_non_httpx_error_not_transient():
    assert is_transient_http_error(ValueError("x")) is False


# ── call_with_retry ──────────────────────────────────────────────

def test_retries_transient_then_succeeds():
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) <= 2:
            raise _status_error(503)
        return "ok"

    assert call_with_retry(flaky, label="t") == "ok"
    assert len(calls) == 3  # 首发失败 2 次 + 第 3 次成功


def test_raises_after_exhausting_retries(monkeypatch):
    monkeypatch.setattr(cfg, "TOOL_NETWORK_RETRY_MAX_ATTEMPTS", 2)
    calls = []

    def always_fail():
        calls.append(1)
        raise _status_error(500)

    with pytest.raises(httpx.HTTPStatusError):
        call_with_retry(always_fail)
    assert len(calls) == 3  # 首发 + 2 次重试


def test_does_not_retry_business_error():
    calls = []

    def fail_400():
        calls.append(1)
        raise _status_error(400)

    with pytest.raises(httpx.HTTPStatusError):
        call_with_retry(fail_400)
    assert len(calls) == 1, "4xx 业务错误不该被重试"


def test_does_not_retry_non_http_exception():
    calls = []

    def fail_custom():
        calls.append(1)
        raise RuntimeError("content type mismatch")

    with pytest.raises(RuntimeError):
        call_with_retry(fail_custom)
    assert len(calls) == 1


def test_zero_attempts_means_no_retry(monkeypatch):
    monkeypatch.setattr(cfg, "TOOL_NETWORK_RETRY_MAX_ATTEMPTS", 0)
    calls = []

    def flaky():
        calls.append(1)
        raise _status_error(503)

    with pytest.raises(httpx.HTTPStatusError):
        call_with_retry(flaky)
    assert len(calls) == 1
