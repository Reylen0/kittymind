"""工具守护栏单元测试（无需 LLM）"""

import json
import pytest

from kittymind.tools.guardrails import (
    GuardrailController,
    GuardrailTurnState,
    ToolCallSignature,
)
from kittymind.tools.executor import ToolExecutor
from kittymind.tools.base import BaseTool, ToolResult


# ── Fixtures ─────────────────────────────────────────────────────────

@pytest.fixture
def ctrl():
    """默认控制器（按 HARD_STOP 配置决定是否 block）。"""
    return GuardrailController()


@pytest.fixture
def warn_only_ctrl(monkeypatch):
    """显式关掉 HARD_STOP 的控制器（仅 warn 不 block）。"""
    from kittymind.config import cfg
    monkeypatch.setattr(cfg, "TOOL_GUARDRAIL_HARD_STOP", False)
    return GuardrailController()


@pytest.fixture
def state():
    """每个测试独立的一份每轮状态（模拟一轮对话）。"""
    return GuardrailTurnState()


# ── GuardrailController — 精确失败循环 warn ──────────────────────────

def test_exact_failure_warn(ctrl, state):
    args = {"command": "cat /nope"}
    for i in range(1, 4):
        dec = ctrl.after_call(state, "bash", args, "Error: no such file", True)
        if i < 2:
            assert dec.action == "allow", f"should allow at count {i}"
        else:
            assert dec.action == "warn"
            assert "相同参数" in dec.message

def test_exact_failure_blocks_by_default(ctrl, state):
    """默认 block：长任务里用户多半不在盯着，不能只提示。

    每次失败结果不同，避免被无条件生效的 identical_streak_block 抢答——
    断言到具体 code，确保验的是 hard_stop 那条路径。
    """
    args = {"command": "cat /nope"}
    for i in range(5):
        ctrl.after_call(state, "bash", args, f"Error: no such file ({i})", True)
    dec = ctrl.before_call(state, "bash", args)
    assert dec.is_block
    assert dec.code == "exact_failure_block"

def test_exact_failure_warn_only_when_hard_stop_disabled(warn_only_ctrl, state):
    """显式关掉 HARD_STOP 后，退回只提示（before_call 不拦）。"""
    args = {"command": "cat /nope"}
    for i in range(10):
        warn_only_ctrl.after_call(state, "bash", args, f"Error: no such file ({i})", True)
    dec = warn_only_ctrl.before_call(state, "bash", args)
    assert not dec.is_block


# ── GuardrailController — 同工具不同参失败 warn ─────────────────────

def test_same_tool_failure_warn(ctrl, state):
    for i in range(1, 5):
        dec = ctrl.after_call(state, "bash", {"command": f"cat /nope{i}"}, "Error: fail", True)
        if i < 3:
            assert dec.action in ("allow", "warn") or dec.count < 3
    # 第 3 次起应有 warn
    assert dec.action == "warn"


def test_same_tool_failure_cleared_by_idempotent_success(ctrl, state):
    """幂等工具（如 grep）换对参数成功一次后，连环失败计数应清零——
    不该只对变更类工具生效，否则后续偶发失败会在远低于阈值的次数里误报 warn。"""
    for i in range(1, 3):
        ctrl.after_call(state, "grep", {"pattern": f"bad{i}"}, "Error: fail", True)
    # 换个参数成功一次
    ctrl.after_call(state, "grep", {"pattern": "good"}, "match found", False)
    # 再失败 1 次：若计数未清零会是 3（达到 warn 阈值），清零后应只是 1
    dec = ctrl.after_call(state, "grep", {"pattern": "bad3"}, "Error: fail", True)
    assert dec.action == "allow"
    assert state.same_tool_failure_counts["grep"] == 1


# ── GuardrailController — 无进展空转 ────────────────────────────────

def test_no_progress_warn_idempotent(ctrl, state):
    args = {"path": "/tmp/file.txt"}
    result = "hello"
    for i in range(1, 4):
        dec = ctrl.after_call(state, "file_read", args, result, False)
        if i < 2:
            assert dec.action == "allow"
        else:
            assert dec.action == "warn"
            assert "相同结果" in dec.message

def test_no_progress_not_triggered_for_mutating(ctrl, state):
    """变更工具（bash）即使返回相同结果也不触发无进展。"""
    for _ in range(5):
        dec = ctrl.after_call(state, "bash", {"command": "echo hi"}, "hi", False)
    assert dec.action == "allow"

def test_no_progress_different_results_resets(ctrl, state):
    """幂等工具返回不同结果时计数重置。"""
    for r in ["a", "b", "a", "a"]:
        dec = ctrl.after_call(state, "file_read", {"path": "x"}, r, False)
    # 最后只连续 2 次 "a"，应仅 warn（count=2）
    assert dec.count == 2


# ── GuardrailController — 连续相同调用流（取代 gate-0）──────────────

def test_identical_streak_blocks_unconditionally(ctrl, state):
    """连续 3 次相同 (sig, result) 无条件 block，不受 HARD_STOP 影响。"""
    args = {"path": "x"}
    result = "same"
    # 第 1、2 次不触发（count=1,2）
    for _ in range(2):
        ctrl.after_call(state, "file_read", args, result, False)
        dec = ctrl.before_call(state, "file_read", args)
        assert not dec.is_block
    # 第 3 次 after_call 后，before_call 应 block
    ctrl.after_call(state, "file_read", args, result, False)
    dec = ctrl.before_call(state, "file_read", args)
    assert dec.is_block
    assert "identical_streak_block" in dec.code

def test_identical_streak_reset_on_different_result(ctrl, state):
    """不同结果打断连续流，重置计数。"""
    for _ in range(3):
        ctrl.after_call(state, "file_read", {"path": "x"}, "same", False)
    ctrl.after_call(state, "file_read", {"path": "x"}, "different", False)
    dec = ctrl.before_call(state, "file_read", {"path": "x"})
    assert not dec.is_block

def test_identical_streak_reset_on_different_args(ctrl, state):
    """不同参数打断连续流。"""
    for _ in range(3):
        ctrl.after_call(state, "file_read", {"path": "x"}, "r", False)
    ctrl.after_call(state, "file_read", {"path": "y"}, "r", False)
    dec = ctrl.before_call(state, "file_read", {"path": "x"})
    assert not dec.is_block


# ── GuardrailController — 进展重置 ──────────────────────────────────

def test_progress_resets_exact_failure(ctrl, state):
    """变更类工具成功后，相同 sig 的失败计数视为新实验。"""
    args = {"command": "cat /nope"}
    # 先触发精确失败 warn
    for _ in range(3):
        ctrl.after_call(state, "bash", args, "Error: fail", True)
    # 一次成功的变更操作（不同命令）
    ctrl.after_call(state, "bash", {"command": "echo ok"}, "ok", False)
    # 再失败，exact 计数应已清零，不再是 warn
    dec = ctrl.after_call(state, "bash", args, "Error: fail", True)
    assert dec.count == 1  # 视为第 1 次，非延续


# ── GuardrailController — 每轮状态由调用方持有 ──────────────────────

def test_new_turn_state_starts_fresh(ctrl):
    """每轮状态是调用方新建的普通对象：换一份新的 state 就是从零开始，不需要专门的 reset 方法。"""
    args = {"command": "cat /nope"}
    old_state = GuardrailTurnState()
    for _ in range(4):
        ctrl.after_call(old_state, "bash", args, "Error: fail", True)

    new_state = GuardrailTurnState()
    dec = ctrl.after_call(new_state, "bash", args, "Error: fail", True)
    assert dec.action == "allow"
    assert dec.count == 1
    # 旧的 state 对象本身不受影响（证明状态确实是独立对象，不是共享单例）
    assert old_state.exact_failure_counts[ToolCallSignature.from_call("bash", args)] == 4


# ── ToolExecutor 集成 ────────────────────────────────────────────────

class _FakeTool(BaseTool):
    """可配置返回值的假工具，直接覆写 run 绕过 param_class 解析。"""
    name: str = "fake"
    description: str = "test"

    def __init__(self, result="ok", ok=True):
        super().__init__()
        self._result = result
        self._ok = ok

    def execute(self, parameters):
        return ToolResult(self._ok, self._result)

    def run(self, args: dict) -> ToolResult:
        return ToolResult(self._ok, self._result)


class _FakeRegistry:
    def __init__(self, tool):
        self._tool = tool
    def get(self, name):
        return self._tool


def _make_call(name="fake", args=None):
    return {
        "id": "call_1",
        "function": {
            "name": name,
            "arguments": json.dumps(args or {}),
        },
    }


async def test_executor_block_skips_execution():
    """守护栏 block 时工具不执行，返回合成结果。"""
    tool = _FakeTool("ok")
    ctrl = GuardrailController()
    reg = _FakeRegistry(tool)
    executor = ToolExecutor(reg, guardrail=ctrl)

    args = {}
    call = _make_call(args=args)
    state = GuardrailTurnState()

    # 跑满 streak（after_call 3 次相同）
    for _ in range(3):
        ctrl.after_call(state, "fake", args, "same", False)

    result = await executor.execute(call, guardrail_state=state)
    assert "已阻断" in result["content"]
    # 确认工具本身没被调用（返回值不含 "ok"）
    assert "ok" not in result["content"]


async def test_executor_warn_appends_guidance():
    """守护栏 warn 时工具结果尾部追加中文指导。"""
    tool = _FakeTool("Error: fail", ok=False)
    ctrl = GuardrailController()
    reg = _FakeRegistry(tool)
    executor = ToolExecutor(reg, guardrail=ctrl)

    args = {"cmd": "x"}
    call = _make_call(args=args)
    state = GuardrailTurnState()

    # 执行 2 次触发 warn（exact_failure_warn 阈值 = 2）
    await executor.execute(call, guardrail_state=state)
    result = await executor.execute(call, guardrail_state=state)
    assert "守护栏警告" in result["content"]


async def test_executor_hard_deny_without_ask_fn():
    """arm -rf / 硬拒绝即使 ask_fn=None 也生效。"""
    tool = _FakeTool("ok")
    reg = _FakeRegistry(tool)
    executor = ToolExecutor(reg)  # 无 guardrail 无 ask_fn
    call = {
        "id": "x",
        "function": {"name": "bash", "arguments": json.dumps({"command": "rm -rf /"})}
    }
    result = await executor.execute(call)
    assert "Permission denied" in result["content"]


async def test_executor_fresh_turn_context_resets_guardrail():
    """新建一份 GuardrailTurnState 就是从零开始，不需要专门的 begin_turn 方法。"""
    tool = _FakeTool("Error: fail", ok=False)
    ctrl = GuardrailController()
    reg = _FakeRegistry(tool)
    executor = ToolExecutor(reg, guardrail=ctrl)

    call = _make_call()
    state = GuardrailTurnState()
    for _ in range(4):
        await executor.execute(call, guardrail_state=state)

    # 新的一轮：新建 GuardrailTurnState，第 1 次不应有 warn
    new_state = GuardrailTurnState()
    result = await executor.execute(call, guardrail_state=new_state)
    assert "守护栏警告" not in result["content"]
