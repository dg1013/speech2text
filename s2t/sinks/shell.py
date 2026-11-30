"""Run a program named in actions.yaml with the spoken text. Only programs written there run: the text replaces
{text} in their arguments and, with the rest of the segment, arrives as JSON on their input; no shell is involved.
They get `timeout` seconds."""
import asyncio
import json


async def run(argv, text, payload, timeout=30.0):
    args = [str(a).replace("{text}", text) for a in argv]
    proc = await asyncio.create_subprocess_exec(*args, stdin=asyncio.subprocess.PIPE,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(json.dumps(payload, ensure_ascii=False).encode()),
                                          timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError(f"{args[0]} took longer than {timeout:g}s and was stopped")
    if proc.returncode:
        raise RuntimeError(f"{args[0]} exited with {proc.returncode}: {err.decode(errors='replace').strip()[-300:]}")
    return out.decode(errors="replace").strip()
