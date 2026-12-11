"""
Programmatic MCP client (no LLM): launches kg_server.py over stdio and
calls the tools directly.

    python seed_harry_potter.py
    python client_demo.py
"""
from __future__ import annotations

import asyncio
import os
import sys

from dotenv import load_dotenv
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

load_dotenv()

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER = StdioServerParameters(
    command=sys.executable,
    args=[os.path.join(HERE, "kg_server.py")],
    env={**os.environ, "KG_STORE": os.getenv("KG_STORE", os.path.join(HERE, "harry_potter.rl"))},
)


def as_text(result) -> str:
    return "\n".join(c.text for c in result.content if getattr(c, "type", "") == "text")


async def call(session: ClientSession, tool: str, args: dict) -> None:
    print(f"\n>>> {tool}({args})")
    result = await session.call_tool(tool, args)
    print(("[ERROR] " if result.isError else "") + as_text(result))


async def main() -> None:
    async with stdio_client(SERVER) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print("Available tools:", [t.name for t in (await session.list_tools()).tools])

            await call(session, "get_schema", {})
            # Social knowledge: family, friendship, killings
            await call(session, "list_relations", {"relation": "KILLED"})
            await call(session, "list_relations", {"relation": "MARRIED_TO"})
            await call(session, "get_neighbors", {"name": "Sirius Black", "depth": 1})
            await call(session, "add_relation", {
                "source": "Luna Lovegood", "relation": "friend of", "target": "Ginny Weasley"})
            await call(session, "get_entity", {"name": "Hermione Granger"})
            await call(session, "get_neighbors", {"name": "Hermione Granger", "depth": 1})
            await call(session, "find_path", {"source": "Draco Malfoy", "target": "Expecto Patronum"})
            await call(session, "read_cypher", {"query": (
                "MATCH (k:Entity)-[m:KILLED]->(v:Entity)<-[:CHILD_OF]-(:Entity {name: 'Harry Potter'}) "
                "RETURN k.name AS killer, v.name AS victim, m.period AS period")})
            await call(session, "read_cypher", {"query": (
                "MATCH (p:Wizard)-[:MASTERS]->(:Spell)-[:EFFECTIVE_AGAINST]->"
                "(:Creature {name: 'Dementor'}) RETURN DISTINCT p.name AS wizard")})
            # Safety check: must be rejected
            await call(session, "read_cypher", {"query": "MATCH (n) DETACH DELETE n"})


if __name__ == "__main__":
    asyncio.run(main())
