"""
AI agent: an LLM via OpenRouter + a RelateDB knowledge graph via MCP.

OpenRouter is used on two sides (both configurable through .env):
  1. LLM : OpenAI-compatible Chat Completions API at https://openrouter.ai/api/v1
           (any model that supports tool calling).
  2. MCP : OpenRouter's official remote MCP server (https://mcp.openrouter.ai/mcp,
           Streamable HTTP, Bearer API key) mounted next to the graph server.
           Enable with OPENROUTER_MCP=true.

Flow: tools from all MCP servers are converted to the OpenAI tool format -> the LLM
picks a tool -> the agent calls the MCP tool -> the result is sent back -> repeat
until a final answer.

    export OPENROUTER_API_KEY=...
    python seed_harry_potter.py
    python agent.py "Who killed Sirius Black and how is she related to Narcissa?"
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from contextlib import AsyncExitStack

from dotenv import load_dotenv
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamablehttp_client
from openai import AsyncOpenAI

load_dotenv()

HERE = os.path.dirname(os.path.abspath(__file__))
BASE_URL = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
MODEL = os.getenv("OPENROUTER_MODEL", "google/gemini-3-flash-preview")
USE_OPENROUTER_MCP = os.getenv("OPENROUTER_MCP", "false").lower() in {"1", "true", "yes"}
OPENROUTER_MCP_URL = os.getenv("OPENROUTER_MCP_URL", "https://mcp.openrouter.ai/mcp")
MAX_STEPS = int(os.getenv("AGENT_MAX_STEPS", "10"))

SYSTEM = (
    "You answer questions about the Harry Potter world ONLY from the knowledge graph "
    "reachable through tools prefixed `kg__` (relations: family, friendship, killings, "
    "houses, spells). Start with kg__get_schema if needed; use kg__list_relations for one "
    "relationship type, kg__get_neighbors / kg__find_path to explore, and kg__read_cypher "
    "for complex queries. If the graph does not contain the answer, say it is unknown. "
    "Tools prefixed `openrouter__` are only for questions about models/OpenRouter. "
    "Answer concisely."
)

KG_SERVER = StdioServerParameters(
    command=sys.executable,
    args=[os.path.join(HERE, "kg_server.py")],
    env={**os.environ,
         "KG_STORE": os.getenv("KG_STORE", os.path.join(HERE, "harry_potter.rl")),
         "KG_READ_ONLY": "true"},   # the agent only reads
)


def result_text(result) -> str:
    return "\n".join(c.text for c in result.content if getattr(c, "type", "") == "text")


def fn_name(alias: str, tool: str) -> str:
    """OpenAI function name: only [a-zA-Z0-9_-], max 64 characters."""
    return re.sub(r"[^a-zA-Z0-9_-]", "_", f"{alias}__{tool}")[:64]


async def collect_tools(sessions: dict[str, ClientSession]):
    tools, route = [], {}
    for alias, session in sessions.items():
        for t in (await session.list_tools()).tools:
            if alias == "kg" and t.name.startswith("add_"):
                continue          # store is read-only: hide write tools from the LLM
            name = fn_name(alias, t.name)
            route[name] = (session, t.name)
            tools.append({"type": "function", "function": {
                "name": name, "description": t.description or "",
                "parameters": t.inputSchema or {"type": "object", "properties": {}}}})
    return tools, route


async def _remote_worker(api_key: str, ready: asyncio.Future, stop: asyncio.Event) -> None:
    """Keep the remote MCP connection alive in its own task.

    The Streamable HTTP transport uses an anyio task group whose cancel scope must be
    entered and exited in the same task; a failed connection also cancels that scope.
    With a dedicated task, a failure only means this server is skipped.
    """
    try:
        async with streamablehttp_client(
                OPENROUTER_MCP_URL, headers={"Authorization": f"Bearer {api_key}"}) as (r, w, _):
            async with ClientSession(r, w) as session:
                await asyncio.wait_for(session.initialize(), timeout=20)
                ready.set_result(session)
                await stop.wait()
    except BaseException as err:                       # noqa: BLE001
        if not ready.done():
            ready.set_exception(RuntimeError(type(err).__name__))


async def connect_openrouter_mcp(api_key: str):
    """Connect to OpenRouter's remote MCP server; None on failure (optional)."""
    ready: asyncio.Future = asyncio.get_running_loop().create_future()
    stop = asyncio.Event()
    task = asyncio.create_task(_remote_worker(api_key, ready, stop))

    async def close() -> None:
        stop.set()
        await asyncio.gather(task, return_exceptions=True)

    try:
        session = await asyncio.wait_for(asyncio.shield(ready), timeout=30)
    except Exception as err:
        print(f"[warning] OpenRouter MCP not connected, skipping ({err})", file=sys.stderr)
        await close()
        return None
    return session, close


async def ask(question: str) -> str:
    api_key = os.environ["OPENROUTER_API_KEY"]
    llm = AsyncOpenAI(base_url=BASE_URL, api_key=api_key)

    async with AsyncExitStack() as stack:
        sessions: dict[str, ClientSession] = {}

        r, w = await stack.enter_async_context(stdio_client(KG_SERVER))
        sessions["kg"] = await stack.enter_async_context(ClientSession(r, w))
        await sessions["kg"].initialize()

        if USE_OPENROUTER_MCP:
            remote = await connect_openrouter_mcp(api_key)
            if remote:
                session, closer = remote
                sessions["openrouter"] = session
                stack.push_async_callback(closer)

        tools, route = await collect_tools(sessions)
        print(f"[tools] {len(tools)} from servers: {list(sessions)}", file=sys.stderr)

        messages: list[dict] = [{"role": "system", "content": SYSTEM},
                                {"role": "user", "content": question}]

        for step in range(MAX_STEPS):
            resp = await llm.chat.completions.create(model=MODEL, messages=messages, tools=tools)
            msg = resp.choices[0].message
            messages.append(msg.model_dump(exclude_none=True))
            if not msg.tool_calls:
                return msg.content or ""

            for call in msg.tool_calls:
                session, tool = route[call.function.name]
                args = json.loads(call.function.arguments or "{}")
                print(f"[step {step + 1}] {call.function.name}({args})", file=sys.stderr)
                result = await session.call_tool(tool, args)
                text = result_text(result)
                messages.append({"role": "tool", "tool_call_id": call.id,
                                 "content": ("[ERROR] " if result.isError else "") + text})

    return "Step limit reached without a final answer."


if __name__ == "__main__":
    q = " ".join(sys.argv[1:]) or "Who killed Sirius Black and how is she related to Narcissa?"
    print(asyncio.run(ask(q)))
