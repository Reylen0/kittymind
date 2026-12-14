"""设置面板的后端契约（config/list + config/set）。

核心主张：
  - 只暴露白名单里的配置项，密钥类（LLM_API_KEY 等环境变量）永远不出现在列表里；
  - 未知 key / 类型不符 / 越界一律拒绝，且**一个字节都不写**；
  - 合法写入落进 settings.json，cfg 立即生效，返回哪些项需要重启；
  - 置 null 表示删除该项、回到代码里的默认值；
  - settings.json 里用户手写的、面板不认识的其他键必须原样保留。
"""

import json

import pytest

from kittymind import config as config_mod
from kittymind.config import cfg


@pytest.fixture
def settings_file(tmp_path, monkeypatch):
    """把 settings.json 指到临时文件，返回 path；用例结束把 cfg 恢复原样。"""
    path = tmp_path / "settings.json"
    monkeypatch.setattr(config_mod, "_SETTINGS_FILE", path)
    saved = {k: getattr(cfg, k) for k in config_mod._OVERRIDABLE if hasattr(cfg, k)}
    yield path
    for key, value in saved.items():
        setattr(cfg, key, value)


def _set(values: dict) -> dict:
    from kittymind.settings_schema import apply_settings
    return apply_settings(values)


def _payload() -> dict:
    from kittymind.settings_schema import list_settings
    return list_settings()


def _list() -> list[dict]:
    return _payload()["fields"]


def _field(key: str) -> dict:
    return next(f for f in _list() if f["key"] == key)


# ── 列表 ──────────────────────────────────────────────────────────

def test_list_exposes_known_fields_with_current_values(settings_file):
    fields = _list()
    assert fields
    bash = _field("BASH_TIMEOUT")
    assert bash["value"] == cfg.BASH_TIMEOUT
    assert bash["default"] == 30
    assert bash["kind"] == "int"
    assert bash["overridden"] is False


def test_list_never_exposes_secret_keys(settings_file):
    """密钥只走环境变量，设置面板不该能把它们读出来。"""
    keys = {f["key"] for f in _list()}
    for secret in ("LLM_API_KEY", "LLM_AUX_API_KEY", "WEB_SEARCH_API_KEY", "EMBEDDING_API_KEY"):
        assert secret not in keys
    # 序列化整个响应也不应出现密钥字段
    blob = json.dumps(_list(), ensure_ascii=False)
    assert "API_KEY" not in blob


def test_every_listed_field_is_overridable(settings_file):
    """面板能改的项必须真的能被 settings.json 覆盖，否则保存了也不生效。"""
    for f in _list():
        assert f["key"] in config_mod._OVERRIDABLE, f["key"]
        assert hasattr(cfg, f["key"]), f["key"]


def test_list_marks_restart_required_only_where_actually_needed(settings_file):
    """构造期取值、reload() 改不动的项必须标「需重启」；纯调用期读取的不该误标。"""
    # 这些在 __init__ 时被固化（ToolExecutor 信号量 / 守护栏 / 辅助模型 / 温度）
    for key in ("TOOL_MAX_CONCURRENCY", "TOOL_GUARDRAIL_ENABLED",
                "TOOL_AUDIT_ENABLED", "LLM_AUX_MODEL_ID", "LLM_TEMPERATURE"):
        assert _field(key)["restart_required"] is True, key
    # 这些在每次调用时读 cfg，保存即生效
    for key in ("BASH_TIMEOUT", "TOOL_MAX_OUTPUT", "WEB_SEARCH_MAX_RESULTS",
                "MEMORY_RECALL_MODE", "COMPRESS_TARGET_RATIO"):
        assert _field(key)["restart_required"] is False, key


def test_list_marks_env_overridden_fields(settings_file, monkeypatch):
    """环境变量优先级高于 settings.json：必须如实标出，否则用户改了看不出效果。"""
    monkeypatch.setenv("LLM_AUX_MODEL_ID", "env-model")
    assert _field("LLM_AUX_MODEL_ID")["env_override"] is True
    assert _field("BASH_TIMEOUT")["env_override"] is False


# ── 写入：成功路径 ────────────────────────────────────────────────

def test_set_writes_file_and_takes_effect_immediately(settings_file):
    result = _set({"BASH_TIMEOUT": 7})

    assert result["saved"] == ["BASH_TIMEOUT"]
    assert result["restart_required"] == []
    assert cfg.BASH_TIMEOUT == 7
    on_disk = json.loads(settings_file.read_text(encoding="utf-8"))
    assert on_disk["BASH_TIMEOUT"] == 7
    assert _field("BASH_TIMEOUT")["overridden"] is True


def test_set_reports_restart_required_keys(settings_file):
    result = _set({"TOOL_MAX_CONCURRENCY": 3, "BASH_TIMEOUT": 12})
    assert set(result["saved"]) == {"TOOL_MAX_CONCURRENCY", "BASH_TIMEOUT"}
    assert result["restart_required"] == ["TOOL_MAX_CONCURRENCY"]


def test_set_null_removes_override_and_restores_default(settings_file):
    _set({"BASH_TIMEOUT": 7})
    assert cfg.BASH_TIMEOUT == 7

    result = _set({"BASH_TIMEOUT": None})
    assert result["saved"] == ["BASH_TIMEOUT"]
    assert cfg.BASH_TIMEOUT == 30
    on_disk = json.loads(settings_file.read_text(encoding="utf-8"))
    assert "BASH_TIMEOUT" not in on_disk


def test_set_preserves_unrelated_keys_already_in_file(settings_file):
    settings_file.write_text(
        json.dumps({"BASH_TIMEOUT": 11, "SOME_FUTURE_KEY": {"x": 1}}), encoding="utf-8"
    )
    cfg.reload()
    _set({"BASH_TIMEOUT": 12})

    on_disk = json.loads(settings_file.read_text(encoding="utf-8"))
    assert on_disk["SOME_FUTURE_KEY"] == {"x": 1}
    assert on_disk["BASH_TIMEOUT"] == 12


@pytest.mark.parametrize("key,raw,expected", [
    ("TOOL_GUARDRAIL_ENABLED", False, False),
    ("TOOL_GUARDRAIL_ENABLED", "false", False),   # 前端可能传字符串
    ("TOOL_GUARDRAIL_ENABLED", "true", True),
    ("BASH_TIMEOUT", "45", 45),                   # 数字字符串
])
def test_set_coerces_json_friendly_input(settings_file, key, raw, expected):
    _set({key: raw})
    assert getattr(cfg, key) == expected


# ── 写入：拒绝路径 ────────────────────────────────────────────────

def test_set_rejects_unknown_key_without_writing(settings_file):
    from kittymind.settings_schema import SettingsError
    with pytest.raises(SettingsError) as ei:
        _set({"NOT_A_REAL_SETTING": 1})
    assert "NOT_A_REAL_SETTING" in str(ei.value)
    assert not settings_file.exists()


def test_set_rejects_secret_keys(settings_file):
    """即便知道键名也不能从面板写密钥——它们不属于 settings.json。"""
    from kittymind.settings_schema import SettingsError
    with pytest.raises(SettingsError):
        _set({"LLM_API_KEY": "sk-x"})
    assert not settings_file.exists()


def test_set_rejects_wrong_type(settings_file):
    from kittymind.settings_schema import SettingsError
    with pytest.raises(SettingsError) as ei:
        _set({"BASH_TIMEOUT": "abc"})
    assert "BASH_TIMEOUT" in str(ei.value)


def test_set_rejects_out_of_range(settings_file):
    from kittymind.settings_schema import SettingsError
    with pytest.raises(SettingsError):
        _set({"BASH_TIMEOUT": 0})          # 下限 1
    with pytest.raises(SettingsError):
        _set({"TOOL_MAX_CONCURRENCY": 0})
    assert not settings_file.exists()


def test_set_rejects_enum_value_outside_choices(settings_file):
    from kittymind.settings_schema import SettingsError
    with pytest.raises(SettingsError) as ei:
        _set({"MEMORY_RECALL_MODE": "magic"})
    assert "MEMORY_RECALL_MODE" in str(ei.value)


def test_invalid_batch_writes_nothing_at_all(settings_file):
    """一批里有一项非法 → 整批拒绝，不能出现「一半生效一半没生效」。"""
    from kittymind.settings_schema import SettingsError
    with pytest.raises(SettingsError):
        _set({"BASH_TIMEOUT": 9, "TOOL_MAX_CONCURRENCY": -1})

    assert not settings_file.exists()
    assert cfg.BASH_TIMEOUT == 30


def test_set_does_not_clobber_a_corrupt_settings_file(settings_file):
    """文件本身坏了：报错让人去看，而不是用一份新内容把它覆盖掉。"""
    from kittymind.settings_schema import SettingsError
    settings_file.write_text("{not json", encoding="utf-8")
    with pytest.raises(SettingsError):
        _set({"BASH_TIMEOUT": 5})
    assert settings_file.read_text(encoding="utf-8") == "{not json"


# ── RPC 层 ────────────────────────────────────────────────────────

class _FakeWs:
    def __init__(self):
        self.sent: list[dict] = []

    async def send(self, data: str):
        self.sent.append(json.loads(data))


def _handler():
    from unittest.mock import MagicMock
    from kittymind.agent import KittyAgent
    from server.rpc_handler import RpcHandler

    agent = MagicMock(spec=KittyAgent)
    agent.name = "kitty"
    agent.llm = MagicMock()
    agent.llm.model = "test-model"
    ws = _FakeWs()
    return RpcHandler(agent, ws), ws


async def test_rpc_config_list(settings_file):
    handler, ws = _handler()
    await handler.dispatch({"id": 1, "method": "config/list", "params": {}})
    result = ws.sent[0]["result"]
    assert any(f["key"] == "BASH_TIMEOUT" for f in result["fields"])
    assert result["settings_file"] == str(settings_file)


async def test_rpc_config_set_roundtrip(settings_file):
    handler, ws = _handler()
    await handler.dispatch({"id": 1, "method": "config/set",
                            "params": {"values": {"BASH_TIMEOUT": 21}}})
    assert ws.sent[0]["result"]["saved"] == ["BASH_TIMEOUT"]
    assert cfg.BASH_TIMEOUT == 21


async def test_rpc_config_set_invalid_returns_error(settings_file):
    handler, ws = _handler()
    await handler.dispatch({"id": 1, "method": "config/set",
                            "params": {"values": {"BASH_TIMEOUT": -5}}})
    assert ws.sent[0].get("error") is not None


async def test_rpc_config_set_requires_values_object(settings_file):
    handler, ws = _handler()
    for bad in ({}, {"values": []}, {"values": None}, {"values": "x"}):
        ws.sent.clear()
        await handler.dispatch({"id": 1, "method": "config/set", "params": bad})
        assert ws.sent[0].get("error") is not None
