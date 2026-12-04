import asyncio
import contextlib
import os
import shutil
import signal
import sys
from contextvars import ContextVar
from functools import cache

from pydantic import BaseModel, Field

from ..base import BaseTool, ToolResult
from ...config import cfg
from ...common.encoding import decode_subprocess_output
from ._dangerous import find_dangerous

# 由 KittyAgent 在每次 run_conversation 开始前设置
bash_cwd: ContextVar[str] = ContextVar("bash_cwd", default=str(cfg.DEFAULT_WORKSPACE_DIR))


@cache
def _find_windows_bash() -> str | None:
    """在 Windows 上定位真正的 bash.exe（通常随 Git for Windows 安装）。

    create_subprocess_shell 在 Windows 上固定经 cmd.exe 执行，不是可选项。
    模型习惯写的 POSIX 语法（管道、&&、Git Bash 风格的 /g/... 路径）在 cmd.exe
    下会失败，报错是 Windows API 的路径未找到文案，模型拿不到换语法的信号，
    于是反复重试同一种写法。这里优先找真 bash.exe，找不到再退化到 cmd.exe。
    """
    candidates: list[str] = []
    # Git for Windows 可以装在任意盘符/目录（如 F:\git\Git），不能假设
    # Program Files。git.exe 可能出现在 <root>\cmd、<root>\mingw64\bin、
    # <root>\usr\bin 等多处，因此从它的实际位置逐级向上找含 bin\bash.exe
    # 的祖先目录，而不是固定往上退两级。bin\bash.exe 是 Git Bash 的标准
    # 启动器（会正确初始化 MSYS 环境），优先于 PATH 上的 usr\bin\bash.exe。
    git = shutil.which("git")
    if git:
        cur = os.path.dirname(git)
        for _ in range(4):
            candidates += [
                os.path.join(cur, "bin", "bash.exe"),
                os.path.join(cur, "usr", "bin", "bash.exe"),
            ]
            parent = os.path.dirname(cur)
            if parent == cur:
                break
            cur = parent
    found = shutil.which("bash")
    if found:
        candidates.append(found)
    candidates += [
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files (x86)\Git\bin\bash.exe",
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Git", "bin", "bash.exe"),
    ]
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return None


class BashToolParam(BaseModel):
    command: str = Field(description="要执行的 shell 命令")
    timeout: int = Field(
        default_factory=lambda: cfg.BASH_TIMEOUT,
        description="超时秒数（默认取 cfg.BASH_TIMEOUT，上限 cfg.BASH_MAX_TIMEOUT）",
    )


class BashTool(BaseTool):
    """执行 Shell 命令工具"""
    name: str = "bash"
    description: str = (
        "在本地执行 shell 命令并返回标准输出和标准错误。"
        "命令同步执行并有超时上限，请勿运行不会自行退出的长驻进程（如开发服务器、watch）。"
        "工作目录已自动设为本轮工作区，通常无需 cd；确需切换时按所在 shell 的语法书写。"
        "Windows 上若检测到 Git Bash 则按 POSIX 语法执行；未检测到时退化为 cmd.exe，"
        "此时请改用 Windows 原生路径（盘符加完整路径），而非 Git Bash 的 /c/... 映射路径。"
    )
    param_class = BashToolParam
    # 走 asyncio 子进程而不是 subprocess.run + to_thread：后者的 task.cancel()
    # 只是不再等待线程，线程里真正跑着的 subprocess 杀不掉，会在后台裸跑到自然
    # 结束。原生 await 让取消点落在协程自己身上，能在 CancelledError 里真正
    # 把子进程杀掉。
    is_async = True

    def execute(self, parameters: BashToolParam) -> ToolResult:
        raise RuntimeError("bash 已改为异步工具，只能通过 aexecute() 调用")

    async def aexecute(self, parameters: BashToolParam) -> ToolResult:
        command = parameters.command.strip()
        # 与 permission 闸门 1 共用同一份黑名单（builtin/_dangerous.py）。
        # 这里再查一遍不是冗余：aexecute() 可以被直接调用而绕过 ToolExecutor，
        # 那样闸门 1 根本不会跑。两处同源，因此不存在"两份黑名单漂移"的老问题。
        reason = find_dangerous(command)
        if reason is not None:
            return ToolResult(False, f"Error: 危险命令已阻止 — {reason}")

        # 夹住超时：防止模型传入过大值导致长时间阻塞
        timeout = max(1, min(parameters.timeout, cfg.BASH_MAX_TIMEOUT))

        cwd = bash_cwd.get()

        win_bash = _find_windows_bash() if sys.platform == "win32" else None

        try:
            if sys.platform == "win32" and win_bash:
                # 找到真 bash.exe：POSIX 语法（管道、&&、Git Bash 驱动器路径）按预期工作，
                # 不必再经 cmd.exe 翻译。
                proc = await asyncio.create_subprocess_exec(
                    win_bash, "-c", command, cwd=cwd,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                )
            elif sys.platform == "win32":
                # 没有 Git Bash：退化到 cmd.exe——语义不同，失败时在结果里如实
                # 标注，而不是让模型对着路径未找到的报错反复重试同一种 POSIX 写法。
                proc = await asyncio.create_subprocess_shell(
                    command, cwd=cwd,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                )
            else:
                # start_new_session=True：命令进程自成一个新的进程组（pgid=pid），
                # _kill() 据此用 os.killpg 把它和它 fork 出的所有子进程一并杀掉——
                # 不开这个的话，`bash -c "a | b"` 这类管道场景下 kill 只能杀到
                # bash 本身，管道另一端的进程会变成孤儿继续裸跑。
                proc = await asyncio.create_subprocess_exec(
                    "bash", "-c", command, cwd=cwd,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    start_new_session=True,
                )
        except Exception as e:
            return ToolResult(False, f"错误: {e}")

        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            await _kill(proc)
            return ToolResult(False, f"错误: 命令执行超时 ({timeout}s)")
        except asyncio.CancelledError:
            # task.cancel()（用户点"停止"）落在这里：子进程必须真被杀掉，否则
            # 它会继续在后台裸跑——这正是本方法要解决的问题，所以 kill 之后
            # 仍需原样重新抛出 CancelledError，取消语义不能被这里吞掉。
            await _kill(proc)
            raise
        except Exception as e:
            await _kill(proc)
            return ToolResult(False, f"错误: {e}")

        # 子进程按字节捕获（不在创建子进程时固定 text/encoding）：是否是
        # UTF-8 输出取决于具体跑的命令，解码策略见 _encoding.decode_subprocess_output。
        stdout = decode_subprocess_output(stdout_b)
        stderr = decode_subprocess_output(stderr_b)

        parts = [f"[工作目录: {cwd}]"]
        if stdout: parts.append(stdout[:cfg.TOOL_MAX_OUTPUT])
        if stderr: parts.append(f"[stderr]\n{stderr[:cfg.TOOL_MAX_OUTPUT]}")
        if proc.returncode != 0: parts.append(f"[退出码: {proc.returncode}]")
        if proc.returncode != 0 and sys.platform == "win32" and not win_bash:
            parts.append(
                "[提示: 本机未检测到 Git Bash，该命令实际由 cmd.exe 执行，"
                "不支持管道/&&/Git-Bash 映射路径（/c/...）等 POSIX 语法，"
                "请改用 cmd.exe 兼容写法或 Windows 原生路径]"
            )
        content = "\n".join(parts) if len(parts) > 1 else parts[0] + "\n(无输出)"
        return ToolResult(proc.returncode == 0, content)


async def _kill(proc: asyncio.subprocess.Process) -> None:
    """杀掉子进程及其派生的子孙进程，等它们真正退出。

    直接 `proc.kill()` 只杀得到 asyncio 直接认识的那一个进程：
      - Windows 上 shell（cmd.exe）会为真正执行的命令另起一个子进程，
        TerminateProcess 不会连带杀掉它的子进程（Windows 没有 POSIX 那种
        进程组语义），必须用 `taskkill /T` 按整条进程树去杀。
      - POSIX 上创建时已 `start_new_session=True`（pgid=pid），用
        `os.killpg` 把整个进程组一起杀，覆盖 shell 内部再 fork 出的子进程
        （管道/子 shell 等场景）。
    进程已经自然结束时，kill/wait 都会安静地失败，不是错误。
    """
    if proc.returncode is not None:
        return
    with contextlib.suppress(Exception):
        if sys.platform == "win32":
            killer = await asyncio.create_subprocess_exec(
                "taskkill", "/F", "/T", "/PID", str(proc.pid),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            await killer.wait()
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(Exception):
        await proc.wait()
