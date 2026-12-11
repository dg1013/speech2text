"""vimBot for "computer, vim: ...": its MCP server turns an editing instruction into one vim command,
checked against the text being edited.

The text and cursor come from the vim you started as `vim --servername VIM` (vim-gtk3 has the client-server
feature; WSLg provides the X display it uses), or from the vim of the newest clipboard edit still open
(s2t/sinks/vim_folder.py), and the command goes onto that vim's command line without being run: you check it and
press Enter. Without such a vim the buffer is empty, and vimBot, which tests its answers on
the buffer, will mostly answer with a question first.

The model runs separately (vLLM on 127.0.0.1:8011, about 13.5 GB of GPU memory); start_model() runs
scripts/vimbot_server.sh, which starts vimBot's own server with usage reports and downloads off, and reports its
progress every few seconds with an estimate from its earlier starts (s2t/launch.py). The MCP server
is spoken to over its standard input and output, one JSON-RPC message per line, so the mcp package isn't needed
here. Its log goes to ~/.cache/s2t/vimbot-mcp.log, the model server's to ~/.cache/s2t/vimbot-model.log.
"""
import asyncio
import itertools
import json
import os
import re
import signal
import time
import urllib.request

from s2t import launch
from s2t.sinks.http import local_opener

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOGS = os.path.expanduser("~/.cache/s2t")
MODEL_LOG = os.path.join(LOGS, "vimbot-model.log")
PROTOCOL = "2025-06-18"
NAME = "vimBot's model server"  # as the status lines call it, and as s2t/launch.py remembers its start times
GUESS = "vLLM usually takes a minute or two"
TRAILING_VIM = re.compile(r"[\W_]*\b(?:using|with|in|via)[\W_]+vim(?:[\W_]*b(?:ot|it|a)?)?[\W_]*$", re.I)


def instruction(text):
    """An instruction for vimBot without a trailing "using vim": what to do, not what with ("change the clipboard to
    lowercase using vim" asks for "lowercase")."""
    return TRAILING_VIM.sub("", text).strip()


class VimBot:
    def __init__(self, conf):
        self.conf = conf  # the settings' vim: section (local.yaml)
        self.target = None  # the vim server to work on: a clipboard edit's while one is open, else conf's servername
        self.model_url = conf.get("model", "http://127.0.0.1:8011")
        self.last_used = None  # time.monotonic() of the last vim command
        self._mcp = None
        self._ids = itertools.count(1)
        self._model = None  # the model server we started
        self.starting = False

    # --- the model server ---

    async def model_up(self):
        opener = local_opener()

        def probe():
            try:
                with opener.open(self.model_url + "/health", timeout=2) as response:
                    return response.status == 200
            except OSError:
                return False

        return await asyncio.to_thread(probe)

    @property
    def started_model(self):
        """True while a model server this scribe started is running."""
        return self._model is not None and self._model.returncode is None

    async def start_model(self, note, timeout=600):
        """Start the model server and follow it up: a line every few seconds with the time so far, the estimate
        from its earlier starts and vLLM's latest log line, then "up after"."""
        os.makedirs(LOGS, exist_ok=True)
        log = open(MODEL_LOG, "ab")
        self.starting = True
        env = {**os.environ, "VIMBOT_DIR": self.conf["dir"]} if self.conf.get("dir") else None  # where vimBot is
        try:
            self._model = await asyncio.create_subprocess_exec(
                os.path.join(ROOT, "scripts", "vimbot_server.sh"), stdin=asyncio.subprocess.DEVNULL, stdout=log,
                stderr=log, env=env, start_new_session=True)  # own process group, so stop_model() ends every worker
            note(f"starting {NAME} (log: ~/.cache/s2t/vimbot-model.log); {launch.heads_up(NAME, guess=GUESS)}")
            try:
                await launch.watch(NAME, self.model_up, note, proc=self._model, log=MODEL_LOG, timeout=timeout,
                                   guess=GUESS)
            except RuntimeError:
                await self.stop_model()  # one that never came up is no use half-loaded
                raise
        finally:
            self.starting = False
            log.close()

    async def stop_model(self):
        if not self.started_model:
            return
        os.killpg(self._model.pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(self._model.wait(), 30)
        except asyncio.TimeoutError:
            os.killpg(self._model.pid, signal.SIGKILL)
            await self._model.wait()
        self._model = None

    # --- the MCP server ---

    async def _ensure_mcp(self):
        if self._mcp is not None and self._mcp.returncode is None:
            return
        if not self.conf.get("mcp"):
            raise RuntimeError("vimBot's MCP server isn't set: give its command as vim: mcp: and its folder as "
                               "vim: dir: in local.yaml")
        os.makedirs(LOGS, exist_ok=True)
        with open(os.path.join(LOGS, "vimbot-mcp.log"), "ab") as log:
            self._mcp = await asyncio.create_subprocess_exec(
                *self.conf["mcp"], cwd=self.conf.get("dir"), stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=log, limit=2 ** 24)
        await self._request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                           "clientInfo": {"name": "s2t", "version": "1"}})
        await self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    async def _send(self, msg):
        self._mcp.stdin.write((json.dumps(msg) + "\n").encode())
        await self._mcp.stdin.drain()

    async def _request(self, method, params, timeout=300):
        rid = next(self._ids)
        await self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        while True:
            line = await asyncio.wait_for(self._mcp.stdout.readline(), timeout)
            if not line:
                raise RuntimeError("vimBot's MCP server stopped; see ~/.cache/s2t/vimbot-mcp.log")
            msg = json.loads(line)
            if msg.get("id") == rid and "method" not in msg:
                if "error" in msg:
                    raise RuntimeError(f"vimBot: {msg['error'].get('message', msg['error'])}")
                return msg["result"]
            if msg.get("method") == "ping" and "id" in msg:
                await self._send({"jsonrpc": "2.0", "id": msg["id"], "result": {}})

    async def _tool(self, name, arguments):
        await self._ensure_mcp()
        result = await self._request("tools/call", {"name": name, "arguments": arguments})
        text = "".join(part.get("text", "") for part in result.get("content", []) if part.get("type") == "text")
        if result.get("isError"):
            raise RuntimeError(f"vimBot: {text or result}")
        return result.get("structuredContent") or json.loads(text)

    # --- the vim being edited ---

    async def _vim(self, *args, timeout=5):
        try:
            proc = await asyncio.create_subprocess_exec("vim", "--servername",
                                                        self.target or self.conf.get("servername", "VIM"),
                                                        *args, stdin=asyncio.subprocess.DEVNULL,
                                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        except (OSError, asyncio.TimeoutError):
            return None
        return out.decode(errors="replace") if proc.returncode == 0 else None

    async def buffer(self):
        """(text, line, column) of the vim server's current buffer, or None without one."""
        out = await self._vim("--remote-expr", 'json_encode([getline(1, "$"), line("."), col(".")])')
        if not out:
            return None
        try:
            lines, line, col = json.loads(out)
        except ValueError:
            return None
        return "\n".join(lines) + "\n", line, col

    async def to_command_line(self, command):
        """Put the command on the vim server's command line, unrun. False without a vim server."""
        command = command if command.startswith(":") else ":" + command
        return await self._vim("--remote-send", "<C-\\><C-N>" + command.replace("<", "<lt>")) is not None

    # --- what the dispatcher calls ---

    async def translate(self, instruction):
        self.last_used = time.monotonic()
        found = await self.buffer()
        text, line, col = found or ("", 1, 1)
        result = await self._tool("vimBot_translate", {"instruction": instruction, "buffer": text,
                                                       "cursor_line": line, "cursor_col": col})
        result["from_vim"] = found is not None
        return result

    async def reply(self, dialogue_id, answer):
        self.last_used = time.monotonic()
        return await self._tool("vimBot_reply", {"dialogue_id": dialogue_id, "reply": answer})

    async def close(self):
        if self._mcp is not None and self._mcp.returncode is None:
            self._mcp.stdin.close()
            try:
                await asyncio.wait_for(self._mcp.wait(), 5)
            except asyncio.TimeoutError:
                self._mcp.kill()
