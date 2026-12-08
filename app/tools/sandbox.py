"""Python code execution sandbox.

Isolation model (documented honestly for the demo):
- separate interpreter process (``python -I``: isolated mode, no user site,
  no environment inheritance of PYTHON* vars)
- hard wall-clock timeout, killed with SIGKILL-equivalent on expiry
- stdout/stderr capped
Known limitation (stated, not hidden): no OS-level network/filesystem
restrictions on Windows — production would use containers/gVisor. This is a
demo-grade sandbox sufficient for agent code-tool flows.
"""

import asyncio
import sys
from dataclasses import dataclass

from app.core.logging import get_logger

logger = get_logger(__name__)

MAX_OUTPUT_BYTES = 8 * 1024
DEFAULT_TIMEOUT_SECONDS = 5.0


@dataclass
class SandboxResult:
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool = False
    truncated: bool = False


async def run_python(
    code: str, *, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
) -> SandboxResult:
    if not code or not code.strip():
        raise ValueError("empty code")
    if len(code) > 20000:
        raise ValueError("code too long (max 20000 chars)")

    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-c",
        code,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    timed_out = False
    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(), timeout=timeout_seconds
        )
    except TimeoutError:
        timed_out = True
        process.kill()
        stdout, stderr = await process.communicate()

    def _cap(data: bytes) -> tuple[str, bool]:
        truncated = len(data) > MAX_OUTPUT_BYTES
        return data[:MAX_OUTPUT_BYTES].decode("utf-8", errors="replace"), truncated

    out, out_cut = _cap(stdout)
    err, err_cut = _cap(stderr)
    result = SandboxResult(
        exit_code=None if timed_out else process.returncode,
        stdout=out,
        stderr=err,
        timed_out=timed_out,
        truncated=out_cut or err_cut,
    )
    logger.info(
        "sandbox_executed",
        exit_code=result.exit_code,
        timed_out=timed_out,
        truncated=result.truncated,
    )
    return result
