"""Tavily 搜索后端（https://tavily.com）。专为 LLM 场景设计的搜索 API，国内可直连。"""

from __future__ import annotations

from ...common.net_retry import call_with_retry
from .base import SearchResult


class TavilyBackend:
    def __init__(self, api_key: str, *, base_url: str = "", timeout: int = 10) -> None:
        # 懒导入：没配这个后端的用户不该为它多付启动时间
        import httpx

        self._api_key = api_key
        self._url = (base_url or "https://api.tavily.com").rstrip("/") + "/search"
        self._client = httpx.Client(timeout=timeout)

    def search(self, query: str, top_k: int) -> list[SearchResult]:
        # 瞬时错误（超时/连接失败/429/5xx）内部重试，对模型不可见；
        # 搜索请求只读、幂等，重试无副作用。raise_for_status 必须放在重试闭包
        # 内——放外面的话 5xx 会变成 HTTPStatusError 直接抛出，永远走不到重试。
        def _post():
            resp = self._client.post(self._url, json={
                "api_key": self._api_key,
                "query": query,
                "max_results": top_k,
            })
            resp.raise_for_status()
            return resp

        data = call_with_retry(_post, label="tavily").json()
        return [
            SearchResult(
                title=str(item.get("title") or ""),
                url=str(item.get("url") or ""),
                snippet=str(item.get("content") or ""),
            )
            for item in data.get("results") or []
        ]
