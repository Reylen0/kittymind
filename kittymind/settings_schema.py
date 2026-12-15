"""设置面板的读写层。

设置面板不该直接往 settings.json 里写任意键——那等于把 `_Config._load_settings`
的宽松解析（未知键告警忽略、类型错误沿用默认值）暴露给用户，配错了只会得到一条
stderr 告警。这里给每个可从面板修改的配置项挂一份**显式元数据**（类型 / 区间 /
枚举 / 是否需要重启），读写两向都以它为准：

  - 列表：只把 `FIELDS` 里的项吐给前端，密钥（LLM_API_KEY 等环境变量）根本不在
    白名单里，因而永远读不到、也写不进；
  - 写入：先全量校验，任何一项非法就整批拒绝、一个字节都不落盘——避免出现
    「三个改了、一个没改」这种半生效状态；
  - 生效：校验通过后写文件 + `cfg.reload()`。`restart_required` 标出那些在
    构造期取值（ToolExecutor 信号量 / 守护栏 / 辅助模型 / 温度）的项，它们要
    重启进程才会被重新读取。

**为什么不是从 `_OVERRIDABLE` 自动生成**：那份清单是「允许 settings.json 覆盖」
的安全边界（包含 `USAGE_PRICING` 这类嵌套结构、`WS_ALLOW_NON_LOOPBACK` 这类
危险开关），不是一个 UI 该展示的东西。面板要的是「给人调的旋钮」，两者刻意分开。
"""

from __future__ import annotations

import contextlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import _OVERRIDABLE, _coerce, cfg

__all__ = ["SettingsError", "apply_settings", "list_settings", "settings_file_path"]


class SettingsError(Exception):
    """设置项校验失败。message 直接可展示给用户。"""


@dataclass(frozen=True)
class Field:
    key: str
    group: str
    kind: str                    # int | float | bool | str | enum
    label: str
    hint: str = ""
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[str, ...] = ()
    restart_required: bool = False


# ── 面板暴露的配置项 ──────────────────────────────────────────────
#
# 分组是给人找东西用的，顺序即 UI 顺序。restart_required 的判断依据是
# 「值在对象构造期被读一次」还是「每次调用现读 cfg」：
#   - ToolExecutor 的并发信号量、GuardrailController 的开关、KittyAgent 的
#     aux_llm 与 BaseAgentLLM 的 temperature 都在 __init__ 里固化 → 需重启；
#   - 其余（超时、截断长度、召回策略、压缩比例……）都是在调用路径上现读
#     cfg，保存即生效。

FIELDS: tuple[Field, ...] = (
    # ── 模型 ──
    Field("LLM_TEMPERATURE", "LLM", "float", "主模型温度",
          "越高越发散；摘要类辅助任务另有 LLM_AUX_TEMPERATURE",
          minimum=0.0, maximum=2.0, restart_required=True),
    Field("LLM_MAX_TOKENS", "LLM", "int", "单次响应最大 token",
          "Anthropic 必填；思考型模型的 reasoning token 也占这份预算",
          minimum=256, maximum=131_072),
    Field("LLM_AUX_MODEL_ID", "LLM", "str", "辅助小模型",
          "压缩摘要 / 记忆提取用的模型；留空则回退主模型",
          restart_required=True),
    Field("LLM_AUX_TEMPERATURE", "LLM", "float", "辅助模型温度",
          "抽取类任务建议偏低", minimum=0.0, maximum=2.0),
    Field("LLM_AUX_MAX_TOKENS", "LLM", "int", "辅助模型最大 token",
          "思考型小模型容易把预算耗在 reasoning 上导致正文为空，给足",
          minimum=256, maximum=131_072),
    Field("LLM_CONTEXT_WINDOW", "LLM", "int", "上下文窗口",
          "模型可容纳的 token 数，用于压缩阈值计算",
          minimum=8_192, maximum=4_194_304),
    Field("LLM_RESERVED_OUTPUT_TOKENS", "LLM", "int", "预留输出 token",
          "从窗口里划出来留给回复，effective = 窗口 - 预留",
          minimum=256, maximum=262_144),
    Field("LLM_TRACE_LEVEL", "LLM", "enum", "LLM 调用留档",
          "排查问题时调高；all 会让留档文件增长很快",
          choices=("off", "on_error", "all")),
    Field("LLM_RETRY_MAX_ATTEMPTS", "LLM", "int", "LLM 重试次数",
          "仅瞬时错误（网络 / 429 / 5xx）重试，不含首次尝试",
          minimum=0, maximum=10),
    Field("LLM_RETRY_BASE_DELAY", "LLM", "float", "LLM 重试退避基数",
          "第 n 次重试等待 base × 2ⁿ 秒", minimum=0.1, maximum=30.0),

    # ── Agent 与工具 ──
    Field("AGENT_MAX_ITERATIONS", "Agent", "int", "单轮最大迭代",
          "ReAct 循环步数上限", minimum=1, maximum=500),
    Field("TOOL_MAX_OUTPUT", "Agent", "int", "工具输出截断长度",
          "单条工具结果超过此字符数即截断", minimum=1_000, maximum=1_000_000),
    Field("TOOL_MAX_CONCURRENCY", "Agent", "int", "工具并发上限",
          "一批只读调用的并行度", minimum=1, maximum=32, restart_required=True),
    Field("PERMISSION_ASK_TIMEOUT", "Agent", "int", "审批等待秒数",
          "超时按拒绝处理并撤回弹窗", minimum=10, maximum=3_600),
    Field("TOOL_GUARDRAIL_ENABLED", "Agent", "bool", "启用工具守护栏",
          "检测同参失败 / 无进展的循环调用", restart_required=True),
    Field("TOOL_GUARDRAIL_HARD_STOP", "Agent", "bool", "守护栏硬停",
          "达到阈值直接拦截调用（默认开）；关闭后退回仅提示",
          restart_required=True),
    Field("TOOL_AUDIT_ENABLED", "Agent", "bool", "工具调用审计",
          "SQLite + JSONL 双写", restart_required=True),
    Field("TOOL_REDACT_ENABLED", "Agent", "bool", "审计脱敏",
          "对工具输出与审计参数中的密钥做遮蔽"),

    # ── 命令与文件 ──
    Field("BASH_TIMEOUT", "工具", "int", "bash 默认超时",
          "秒；模型未指定 timeout 时使用", minimum=1, maximum=3_600),
    Field("BASH_MAX_TIMEOUT", "工具", "int", "bash 超时硬上限",
          "模型传入的 timeout 会被夹到此值", minimum=1, maximum=3_600),
    Field("GIT_TIMEOUT", "工具", "int", "git 超时", "秒", minimum=1, maximum=600),
    Field("FILE_READ_MAX_LINES", "工具", "int", "读取行数上限",
          "file_read 单次最多返回的行数", minimum=100, maximum=200_000),
    Field("FILE_WRITE_MAX_BYTES", "工具", "int", "写入字节上限",
          "file_write 单次最大内容体积", minimum=10_000, maximum=50_000_000),
    Field("GREP_MAX_RESULTS", "工具", "int", "搜索命中上限",
          "", minimum=1, maximum=10_000),
    Field("LS_MAX_ENTRIES", "工具", "int", "目录列举上限",
          "", minimum=10, maximum=20_000),

    # ── 记忆 ──
    Field("MEMORY_RECALL_MODE", "记忆", "enum", "召回模式",
          "keyword 是零外发的隐私模式：记忆正文不出本机",
          choices=("auto", "vector", "llm", "keyword")),
    Field("MEMORY_RECALL_MAX_RELEVANT", "记忆", "int", "召回条数",
          "每轮注入 system prompt 的记忆条数", minimum=0, maximum=50),
    Field("MEMORY_RECALL_MAX_BODY_CHARS", "记忆", "int", "召回正文截断",
          "单条记忆最多注入多少字符", minimum=100, maximum=10_000),
    Field("MEMORY_RECALL_TIMEOUT", "记忆", "float", "召回超时",
          "秒；超时降级为关键词结果", minimum=0.5, maximum=60.0),
    Field("MEMORY_CONSOLIDATE_THRESHOLD", "记忆", "int", "整合触发阈值",
          "记忆条数达到此值后触发整合", minimum=1, maximum=100_000),

    # ── 上下文压缩 ──
    Field("COMPRESS_THRESHOLD_RATIO", "上下文", "float", "压缩触发占比",
          "占用超过窗口的此比例即触发压缩", minimum=0.1, maximum=0.95),
    Field("COMPRESS_TARGET_RATIO", "上下文", "float", "压缩目标占比",
          "压缩到窗口的此比例以内", minimum=0.05, maximum=0.9),
    Field("COMPRESS_TAIL_MIN_MSGS", "上下文", "int", "尾部保留条数",
          "压缩时至少保留的最近消息数", minimum=1, maximum=200),
    Field("COMPRESS_MICRO_TOOL_CHARS", "上下文", "int", "工具结果微压缩阈值",
          "单条 tool 结果超过此字符数即修剪", minimum=100, maximum=1_000_000),
    Field("COMPRESS_COOLDOWN_SECONDS", "上下文", "int", "压缩冷却",
          "秒；两次压缩之间的最小间隔，防抖动", minimum=0, maximum=3_600),

    # ── 联网 ──
    Field("WEB_SEARCH_MAX_RESULTS", "联网", "int", "搜索结果条数",
          "", minimum=1, maximum=20),
    Field("WEB_SEARCH_TIMEOUT", "联网", "int", "搜索超时", "秒", minimum=1, maximum=120),
    Field("WEB_EXTRACT_TIMEOUT", "联网", "int", "网页抓取超时", "秒", minimum=1, maximum=300),

    # ── 日志与数据 ──
    Field("LOG_LEVEL", "日志", "enum", "日志级别",
          "改完需重启才作用于已有 logger",
          choices=("DEBUG", "INFO", "WARNING", "ERROR"), restart_required=True),
    Field("USAGE_RETENTION_DAYS", "日志", "int", "用量保留天数",
          "0 = 永久保留", minimum=0, maximum=3_650),
    Field("AUDIT_RETENTION_DAYS", "日志", "int", "审计保留天数",
          "0 = 永久保留", minimum=0, maximum=3_650),
    Field("DB_MAINTENANCE_ENABLED", "日志", "bool", "数据维护",
          "启动自检 / 自动备份 / 空间回收的总开关", restart_required=True),
)

_FIELD_BY_KEY: dict[str, Field] = {f.key: f for f in FIELDS}

# 与 config.py 保持单一来源：漏同步时宁可启动就炸，也不要在面板上展示一个
# 保存后不被 _Config 接受的键。
_mismatch = [k for k in _FIELD_BY_KEY if k not in _OVERRIDABLE]
if _mismatch:  # pragma: no cover - 静态契约，运行期不该触发
    raise RuntimeError(f"settings_schema 里有 _OVERRIDABLE 之外的键：{_mismatch}")


def settings_file_path() -> Path:
    """当前生效的 settings.json 路径（测试会 monkeypatch `_SETTINGS_FILE`，故现取）。"""
    from . import config as _config_mod
    return _config_mod._SETTINGS_FILE


# ── 读 ────────────────────────────────────────────────────────────

def _read_overrides(path: Path) -> dict[str, Any]:
    """读盘上的覆盖项。文件不存在 = 空；内容坏了抛 SettingsError（不能被写入覆盖）。"""
    if not path.is_file():
        return {}
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as e:
        raise SettingsError(f"无法读取 {path}：{e}") from e
    # 与 _Config._load_settings 相同的 JSONC 容忍：允许 // 注释行
    lines = [ln for ln in raw.splitlines() if not ln.lstrip().startswith("//")]
    try:
        data = json.loads("\n".join(lines) or "{}")
    except json.JSONDecodeError as e:
        raise SettingsError(
            f"{path} 不是合法 JSON（第 {e.lineno} 行第 {e.colno} 列：{e.msg}），"
            "请先手工修正"
        ) from e
    if not isinstance(data, dict):
        raise SettingsError(f"{path} 顶层必须是对象")
    return data


def list_settings() -> dict[str, Any]:
    """返回面板要展示的字段 + 当前值 + 磁盘上的覆盖情况。"""
    overrides = _read_overrides(settings_file_path())
    fields = []
    for f in FIELDS:
        fields.append({
            "key": f.key,
            "group": f.group,
            "kind": f.kind,
            "label": f.label,
            "hint": f.hint,
            "value": getattr(cfg, f.key),
            "default": _default_of(f.key),
            "overridden": f.key in overrides,
            # 有同名环境变量时它的优先级高于 settings.json，改了面板也不会生效
            "env_override": bool(os.getenv(f.key)),
            "restart_required": f.restart_required,
            "minimum": f.minimum,
            "maximum": f.maximum,
            "choices": list(f.choices),
        })
    return {
        "fields": fields,
        "settings_file": str(settings_file_path()),
        "groups": list(dict.fromkeys(f.group for f in FIELDS)),
    }


def _default_of(key: str) -> Any:
    """代码里的原始默认值。

    `_Config` 实例上只有「已被覆盖后的值」，原始默认仍在本模块的模块级常量里：
    重新 import 一份拿到未被打补丁的全局量最省事，但那样会触发一次模块体执行
    ——这里改成读类定义前的值来源：`cfg.__init__` 从 globals() 复制，所以直接
    读 config 模块的模块级同名变量即可（实例属性才是被覆盖过的）。
    """
    from . import config as _config_mod
    return getattr(_config_mod, key, getattr(cfg, key, None))


# ── 写 ────────────────────────────────────────────────────────────

def _validate_one(f: Field, raw: Any) -> Any:
    """把前端传来的值规整成 settings.json 里该有的形状；非法抛 SettingsError。"""
    if f.key not in _OVERRIDABLE:
        raise SettingsError(f"{f.key} 不是可修改的配置项")

    value, why = _coerce(_default_of(f.key), raw)
    if why is not None:
        raise SettingsError(f"{f.key}（{f.label}）{why}，收到 {raw!r}")

    if f.kind == "int" and not isinstance(value, int):
        raise SettingsError(f"{f.key}（{f.label}）期望整数，收到 {raw!r}")
    if f.kind == "float" and not isinstance(value, (int, float)):
        raise SettingsError(f"{f.key}（{f.label}）期望数字，收到 {raw!r}")
    if f.kind == "bool" and not isinstance(value, bool):
        raise SettingsError(f"{f.key}（{f.label}）期望布尔值，收到 {raw!r}")

    if f.minimum is not None and value < f.minimum:
        raise SettingsError(f"{f.key}（{f.label}）不能小于 {f.minimum}，收到 {value}")
    if f.maximum is not None and value > f.maximum:
        raise SettingsError(f"{f.key}（{f.label}）不能大于 {f.maximum}，收到 {value}")

    if f.kind == "enum" and f.choices and str(value) not in f.choices:
        raise SettingsError(
            f"{f.key}（{f.label}）只能是 {'/'.join(f.choices)} 之一，收到 {raw!r}"
        )
    return value


def apply_settings(values: dict[str, Any]) -> dict[str, Any]:
    """校验并落盘一批修改；全部合法才写，否则整批拒绝。

    `values[key] = None` 表示删除该项覆盖（回到代码默认值）。
    返回 {"saved": [...], "restart_required": [...]}，restart_required 只包含
    本次确实改动、且需要重启的键。
    """
    if not isinstance(values, dict) or not values:
        raise SettingsError("values 必须是非空对象")

    path = settings_file_path()
    overrides = _read_overrides(path)          # 文件坏了在这里就抛，不往下走

    # 先全量校验，任何一项失败都不落盘
    normalized: dict[str, Any] = {}
    for key, raw in values.items():
        f = _FIELD_BY_KEY.get(key)
        if f is None:
            raise SettingsError(f"未知配置项：{key}")
        normalized[key] = None if raw is None else _validate_one(f, raw)

    saved: list[str] = []
    restart: list[str] = []
    for key, value in normalized.items():
        if value is None:
            overrides.pop(key, None)
        else:
            overrides[key] = value
        saved.append(key)
        if _FIELD_BY_KEY[key].restart_required:
            restart.append(key)

    _write(path, overrides)
    cfg.reload()
    return {"saved": saved, "restart_required": restart}


def _write(path: Path, data: dict[str, Any]) -> None:
    """原子写：先写同目录临时文件再 replace，避免写一半断电留下半个 JSON。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp{os.getpid()}")
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    try:
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, path)
    except OSError as e:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise SettingsError(f"写入 {path} 失败：{e}") from e
