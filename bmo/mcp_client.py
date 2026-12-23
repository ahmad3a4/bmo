"""
MCP servers as BMO tools.

BMO connects to the MCP servers listed under "mcp_servers" in config.json, in
the same shape Claude Desktop and most MCP server READMEs use, so their setup
snippets paste straight in:

    "mcp_servers": {
      "gmail":  {"command": "npx", "args": ["-y", "some-gmail-mcp"], "env": {"KEY": "..."}},
      "remote": {"url": "https://example.com/mcp", "headers": {"Authorization": "Bearer ..."}}
    }

BMO's own extras per server (all optional):
    "tools":    ["search_emails", "read_email"]   only these tools (saves tokens)
    "confirm":  ["send_*", "delete_*"]           ask "are you sure?" first
    "disabled": true                              keep the entry, don't connect
    "timeout":  30                                seconds per tool call

Each server runs in one background asyncio loop. Its tools reach the brain as
"<server>__<tool>" and run through the agent's owner lock and confirmations
like BMO's own skills. A server that drops is reconnected on the next call.
"""
import asyncio
import atexit
import fnmatch
import json
import os
import re
import threading
import time
from contextlib import AsyncExitStack

from bmo.paths import DATA_DIR
from bmo.log import PRIVATE, get_log

log = get_log("MCP")

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.client.streamable_http import streamable_http_client
    from mcp.client.sse import sse_client
    from mcp.shared._httpx_utils import create_mcp_http_client
    HAS_MCP = True
except ImportError:
    HAS_MCP = False

# Groq's free tier allows 8,000 tokens a minute and every tool description is sent
# with each request, so a server without a "tools" list gets at most this many.
DEFAULT_MAX_TOOLS = 10
# Tools that change things get an "are you sure?" unless the server says they only read.
RISKY_NAME = re.compile(r"send|delete|remove|trash|write|create|update|edit|modify|move|post|"
                        r"reply|forward|archive|label|insert|upload|execute|run|kill|purchase|pay",
                        re.I)


def _get(obj, *names, default=None):
    """mcp 2.x uses snake_case fields (input_schema), 1.x camelCase (inputSchema)."""
    for n in names:
        v = getattr(obj, n, None)
        if v is not None:
            return v
    return default


def _schema(tool):
    s = dict(_get(tool, "input_schema", "inputSchema", default={}) or {})
    s.pop("$schema", None)
    s["type"] = "object"
    s.setdefault("properties", {})
    return s


def _result_text(res):
    """A CallToolResult as plain text for the brain."""
    content = _get(res, "content")
    if content is None:
        return "The tool asked for more input than BMO can give by voice."
    parts = []
    for c in content:
        kind = getattr(c, "type", "")
        if kind == "text":
            parts.append(c.text)
        elif kind == "resource":
            r = getattr(c, "resource", None)
            parts.append(getattr(r, "text", None) or f"[file {getattr(r, 'uri', '')}]")
        elif kind:
            parts.append(f"[{kind}]")
    structured = _get(res, "structured_content", "structuredContent")
    if not parts and structured:
        parts.append(json.dumps(structured, ensure_ascii=False))
    text = "\n".join(p for p in parts if p).strip() or "Done (no output)."
    if _get(res, "is_error", "isError"):
        text = "The tool failed: " + text
    return text


class MCPHub:
    def __init__(self, servers, max_result_chars=3000):
        self.max_result_chars = max_result_chars
        self._cfg = {n: c for n, c in (servers or {}).items()
                     if isinstance(c, dict) and not c.get("disabled")}
        self._tools = {}      # brain-facing name -> (server, tool name, schema dict, confirm?)
        self._sessions = {}   # server -> ClientSession
        self._restart = {}    # server -> asyncio.Event
        self._closing = False
        self.enabled = bool(self._cfg) and HAS_MCP
        if self._cfg and not HAS_MCP:
            log.warning("Servers are configured but the mcp package is missing: "
                        "pip install mcp")
        if not self.enabled:
            return
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, daemon=True, name="mcp").start()
        for name, cfg in self._cfg.items():
            asyncio.run_coroutine_threadsafe(self._run_server(name, cfg), self._loop)
        atexit.register(self.close)

    # ── For the brain ────────────────────────────────────────────────────
    def tools(self):
        """Tool definitions for the brain, from the servers connected so far."""
        return [{"type": "function", "function": {"name": full, "description": desc,
                                                   "parameters": schema}}
                for full, (_, _, schema, _, desc) in self._tools.items()]

    def owns(self, name):
        return name in self._tools

    def needs_confirm(self, name):
        return bool(self._tools.get(name, (None,) * 4)[3])

    def label(self, name):
        server, tool = self._tools[name][:2]
        return f"{tool.replace('_', ' ')} ({server})"

    def status(self):
        if not self.enabled:
            return "No MCP servers."
        parts = []
        for name in self._cfg:
            n = sum(1 for s, *_ in self._tools.values() if s == name)
            parts.append(f"{name}: {'connected, %d tools' % n if name in self._sessions else 'not connected'}")
        return "; ".join(parts)

    def wait_ready(self, timeout=20):
        """Block until every server has connected or given up (for tests and startup logs)."""
        end = time.time() + timeout
        while time.time() < end and len(self._sessions) < len(self._cfg):
            time.sleep(0.1)
        return len(self._sessions) == len(self._cfg)

    def call(self, name, args):
        """Run a tool. Returns text for the brain, never raises."""
        if name not in self._tools:
            return f"No MCP tool called {name}."
        server, tool = self._tools[name][:2]
        timeout = float(self._cfg[server].get("timeout", 30))
        fut = asyncio.run_coroutine_threadsafe(self._call(server, tool, args or {}, timeout), self._loop)
        try:
            text = fut.result(timeout + 5)
        except Exception as e:
            text = f"The {server} tool {tool} failed: {type(e).__name__}: {e}"
        if len(text) > self.max_result_chars:
            text = text[:self.max_result_chars] + " …(cut)"
        log.info(f"{server}.{tool}({json.dumps(args, ensure_ascii=False)[:120]}) → "
                 f"{text[:120]!r}", extra=PRIVATE)
        return text

    def close(self, timeout=3):
        if not self.enabled:
            return
        self._closing = True
        for ev in list(self._restart.values()):
            self._loop.call_soon_threadsafe(ev.set)
        time.sleep(min(timeout, 0.5))
        self._loop.call_soon_threadsafe(self._loop.stop)

    # ── Inside the loop ──────────────────────────────────────────────────
    async def _call(self, server, tool, args, timeout):
        session = self._sessions.get(server)
        if session is None:
            return f"BMO isn't connected to {server} right now; try again in a moment."
        try:
            res = await asyncio.wait_for(session.call_tool(tool, args), timeout)
        except asyncio.TimeoutError:
            return f"{server} took longer than {timeout:.0f} seconds to answer."
        except Exception as e:
            # Most likely the server died: reconnect for next time.
            self._restart[server].set()
            return f"The {server} connection failed ({type(e).__name__}: {e}); reconnecting."
        return _result_text(res)

    async def _run_server(self, name, cfg):
        delay = 2
        self._restart[name] = asyncio.Event()
        while not self._closing:
            self._restart[name].clear()
            try:
                async with AsyncExitStack() as stack:
                    read, write = await self._open(stack, name, cfg)
                    session = await stack.enter_async_context(ClientSession(read, write))
                    await asyncio.wait_for(session.initialize(), 60)
                    tools = await self._list_tools(session)
                    self._register(name, cfg, tools)
                    self._sessions[name] = session
                    delay = 2
                    await self._restart[name].wait()
            except Exception as e:
                log.warning(f"{name}: {type(e).__name__}: {e}")
            finally:
                self._sessions.pop(name, None)
                for full in [f for f, v in self._tools.items() if v[0] == name]:
                    del self._tools[full]
            if self._closing:
                break
            await asyncio.sleep(delay)
            delay = min(delay * 2, 300)

    async def _open(self, stack, name, cfg):
        url = cfg.get("url") or cfg.get("serverUrl")
        if url:
            headers = {k: str(v) for k, v in (cfg.get("headers") or {}).items()}
            if cfg.get("transport") == "sse" or url.rstrip("/").endswith("/sse"):
                return await stack.enter_async_context(sse_client(url, headers=headers or None))
            client = await stack.enter_async_context(create_mcp_http_client(headers=headers or None))
            return await stack.enter_async_context(streamable_http_client(url, http_client=client))
        env = dict(os.environ)
        env.update({k: str(v) for k, v in (cfg.get("env") or {}).items()})
        params = StdioServerParameters(command=cfg["command"], args=[str(a) for a in cfg.get("args", [])],
                                       env=env, cwd=cfg.get("cwd"))
        # The server's own log lines go to a file, not BMO's console.
        os.makedirs(DATA_DIR, exist_ok=True)
        errlog = stack.enter_context(open(os.path.join(DATA_DIR, f"mcp_{name}.log"), "a"))
        return await stack.enter_async_context(stdio_client(params, errlog=errlog))

    @staticmethod
    async def _list_tools(session):
        tools, cursor = [], None
        for _ in range(20):
            if cursor:
                from mcp.types import PaginatedRequestParams
                res = await session.list_tools(params=PaginatedRequestParams(cursor=cursor))
            else:
                res = await session.list_tools()
            tools += list(res.tools)
            cursor = _get(res, "next_cursor", "nextCursor")
            if not cursor:
                break
        return tools

    def _register(self, name, cfg, tools):
        wanted = cfg.get("tools")
        if wanted:
            tools = [t for t in tools if any(fnmatch.fnmatch(t.name, w) for w in wanted)]
        elif len(tools) > DEFAULT_MAX_TOOLS:
            log.info(f"{name} offers {len(tools)} tools; using the first {DEFAULT_MAX_TOOLS}. "
                     f"Pick yours with \"tools\": [...] in config.json. All of them: "
                     f"{', '.join(t.name for t in tools)}")
            tools = tools[:DEFAULT_MAX_TOOLS]
        confirm = cfg.get("confirm")
        prefix = re.sub(r"[^A-Za-z0-9_-]", "_", name)
        for t in tools:
            full = f"{prefix}__{re.sub(r'[^A-Za-z0-9_-]', '_', t.name)}"[:64]
            ann = _get(t, "annotations")
            if confirm is not None:     # the owner's list wins
                ask = any(fnmatch.fnmatch(t.name, c) for c in confirm)
            elif ann is not None and _get(ann, "read_only_hint", "readOnlyHint"):
                ask = False
            else:
                ask = bool(RISKY_NAME.search(t.name)
                           or (ann is not None and _get(ann, "destructive_hint", "destructiveHint")))
            desc = (_get(t, "description") or t.name).strip().replace("\n", " ")
            self._tools[full] = (name, t.name, _schema(t), ask, f"[{name}] {desc[:300]}")
        log.info(f"{name}: connected, {len(tools)} tools: "
                 f"{', '.join(t.name for t in tools)}")
