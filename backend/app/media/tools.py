"""External media tool discovery. Always argument arrays, never a shell."""

from __future__ import annotations

import asyncio
import shutil

VERSION_TIMEOUT_SECONDS = 5.0


async def tool_version(binary: str) -> str | None:
    resolved = shutil.which(binary)
    if resolved is None:
        return None
    process = await asyncio.create_subprocess_exec(
        resolved,
        "-version",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), VERSION_TIMEOUT_SECONDS)
    except TimeoutError:
        process.kill()
        await process.wait()
        return None
    first_line = stdout.decode(errors="replace").splitlines()[:1]
    parts = first_line[0].split() if first_line else []
    return parts[2] if len(parts) > 2 else None
