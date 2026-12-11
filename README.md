# Knowledge Graph MCP Server on RelateDB — Harry Potter Case Study

A single database path: **RelateDB** (embedded Cypher graph DB). No Neo4j, no Docker.
The same graph runs in Python (MCP server + agent) and **in the browser** (WebAssembly demo with an in-browser AI agent).

| File | Purpose |
|---|---|
| `kg_server.py` | MCP server (FastMCP) on top of RelateDB (`relate-db`, imported as `relate`) |
| `seed_harry_potter.py` | Populates `harry_potter.rl`; `--export` writes the Cypher script used by the browser demo |
| `client_demo.py` | Programmatic MCP client (no LLM) |
| `agent.py` | LLM agent via **OpenRouter** + MCP tools (local graph, optionally OpenRouter's official MCP server) |
| `web/` + `serve.py` | **WASM demo**: RelateDB in the browser, interactive graph, Cypher editor, in-browser AI agent |

## How we use Relate (and why)

- **Mode: single file.** The graph lives in one persisted file, `harry_potter.rl` (committed to this repo, 56 KB, so judges can inspect it
  without running anything). Open it with `relate.connect("harry_potter.rl")`, or point the Relate CLI at it:
  `relate serve --mcp stdio --database ./harry_potter.rl --read-only`.
  Rebuild it any time with `python seed_harry_potter.py --reset`.
- **Why a single file:** an agent's memory should be portable (copy it, ship it with the repo) and need no server or signup.
  In-memory mode would lose the graph when the app stops; a directory store adds nothing for 34 nodes.
- **Browser mode:** the same engine compiled to WebAssembly (`@relate/relate-wasm`) persists to the browser's OPFS (`opfs://harry-potter-kg-v3`),
  so the demo in `web/` needs no backend and can be hosted on GitHub Pages.
- **What the graph models:** 34 entities and 92 relationships of the Harry Potter world. *Family* (`CHILD_OF`, `MARRIED_TO`, `SIBLING_OF`,
  `COUSIN_OF`, `GODFATHER_OF`), *friendship and rivalry* (`FRIEND_OF`, `ENEMY_OF`), *killings* (`KILLED` with a `book` or `period` property, `DEFEATED`),
  and *world structure* (houses, school, Dumbledore's Army, spells that are `EFFECTIVE_AGAINST` creatures).
- **Why connected context matters here:** questions like "who killed the people closest to Harry?" or "how is Draco connected to the Patronus?"
  need multi-hop traversal across different relationship types. An LLM guessing from memory gets them wrong or invents facts; with the graph,
  the agent calls `find_path` / `read_cypher` and answers only from stored relationships.
- **Relate features used:** Cypher (`MERGE`, `shortestPath`, variable-length paths, `COUNT {}`), relationship properties, `classify()` and the read-only
  access mode as a guardrail for agent-written queries, the Python library, the MCP tools, and WebAssembly.

## Quick start for judges (2 minutes)
```bash
git clone <this repo> && cd relate_kg
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
python client_demo.py     # runs the MCP server on the committed .rl store and calls every tool
python serve.py           # browser demo (WASM) at http://localhost:8000, no API key needed
```
`python agent.py "..."` additionally needs an OpenRouter API key (see `.env.example`); the demo and `client_demo.py` do not.

*Repository topics to set on GitHub:* `relate`, `relate-neo4j-hackathon`.

## Python (MCP server)
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

python seed_harry_potter.py     # create ./harry_potter.rl
python client_demo.py           # exercise every tool over the MCP protocol
OPENROUTER_API_KEY=... python agent.py "Who killed Sirius Black and how is she related to Narcissa?"
mcp dev kg_server.py            # MCP Inspector (optional)
```
Note: RelateDB allows only **one writer process** per store. Seed first, then start the server;
never run `seed` and a writing server at the same time. `KG_READ_ONLY=true` opens the store read-only.
`client_demo.py` adds the friendship Luna → Ginny; run `python seed_harry_potter.py --reset` to get a clean graph again.

Register with Claude Desktop / Claude Code:
```json
{ "mcpServers": { "knowledge-graph": {
    "command": "/path/to/.venv/bin/python",
    "args": ["/path/to/kg_server.py"],
    "env": { "KG_STORE": "/path/to/harry_potter.rl", "KG_READ_ONLY": "true" } } } }
```
Alternative without any Python code: `relate serve --mcp stdio --database ./harry_potter.rl --read-only`
(built-in `read_cypher` and `get_schema` tools).

## Graph model
`seed_harry_potter.py` loads 34 nodes and 92 relationships. All nodes carry the `:Entity` label and a unique `name`; a second label gives the type
(`Wizard`, `Creature`, `House`, `Organization`, `Spell`, `Location`).
- **Family**: `CHILD_OF`, `MARRIED_TO`, `SIBLING_OF`, `COUSIN_OF`, `GODFATHER_OF`
- **Friendship / rivalry**: `FRIEND_OF`, `ENEMY_OF`
- **Killings**: `KILLED` (property `book` or `period`), `DEFEATED`
- **World**: `MEMBER_OF_HOUSE`, `PART_OF`, `STUDIES_AT`, `TEACHES_AT`, `MEMBER_OF`, `HEADQUARTERED_AT`, `MASTERS`, `EFFECTIVE_AGAINST`

`list_relations(relation)` returns one relationship type together with its properties.
The data is a hand-made toy graph (names and relations only, no book text); double-check it before using it as a reference.

## WASM demo in the browser
```bash
python serve.py            # opens http://localhost:8000
```
- The RelateDB engine (`relate_bg.wasm`, npm package `@relate/relate-wasm` 1.6.0) runs in a **module worker**.
- Data is stored in the browser's **OPFS** (survives reloads); falls back to in-memory if OPFS is unavailable.
- Click a node = `get_neighbors`; query chips map to MCP tools; free-form Cypher editor (Ctrl/⌘+Enter); relationship filters (family / friends / conflict).
- Must be served over HTTP, not `file://`. Only one tab may open the same OPFS store.
- To update the engine: `npm install @relate/relate-wasm`, then copy `relate.js relate_bg.wasm trap.js envelope.js opfs.js snippets/` into `web/relate/`.

### In-browser AI agent (no backend)
The **AI agent** tab runs the tool-use loop in JavaScript (`web/agent.js`):
1. The browser sends your question and the tool schemas to `https://openrouter.ai/api/v1/chat/completions` (OpenAI-compatible, `tools` field).
2. When the model returns `tool_calls`, the page runs them against the in-browser engine (`TOOLS` in `web/worker.js`) and sends the results back as `tool` messages, up to 8 steps.
3. Tools are the read-only subset of the MCP server: `get_schema`, `get_entity`, `list_entities`, `get_neighbors`, `find_path`, `list_relations`, `read_cypher`.
   Queries run with `{ readOnly: true }`, so the engine itself rejects any write.

It is bring-your-own-key: the key lives only in page memory and requests go directly from your browser to OpenRouter.
Use a key with a low spend limit and never hard-code a key in a static site.
The tools are called in-process, not over JSON-RPC, so this shows the tool-use pattern; the real MCP protocol is in the Python version.

### Deploy to GitHub Pages
Publish only the `web/` folder (all paths are relative). Example workflow: `.github/workflows/pages.yml` using
`actions/upload-pages-artifact` with `path: web`, then Settings → Pages → Source: *GitHub Actions*.

## Security
- Labels / relationship types are validated by regex (they cannot be parameterized in Cypher); values always go through parameters.
- `read_cypher` uses RelateDB's `Connection.classify()`: only read-type (`r`) queries run. The browser agent uses the engine's read access mode.
- Statement timeout, row limit and read-only mode are configurable through environment variables.
- stdio server: never `print()` to stdout. `mcp<2` is pinned because SDK v2 renamed `FastMCP` to `MCPServer`.

## OpenRouter
OpenRouter is used in two ways by `agent.py`:
1. **LLM**: OpenAI-compatible Chat Completions at `https://openrouter.ai/api/v1` (`OPENROUTER_API_KEY`, `OPENROUTER_MODEL`).
   Pick a model that supports tool calling.
2. **OpenRouter's official MCP server** (`https://mcp.openrouter.ai/mcp`, Streamable HTTP, Bearer API key): `OPENROUTER_MCP=true`.
   It is a developer assistant (model catalog, docs), not an inference provider. If the connection fails, the agent continues with the graph server only.

Tool names are prefixed with the server alias: `kg__...` and `openrouter__...`.

## AI Disclosure
AI used to build this project. This project was built with substantial help from Claude (Anthropic) in a conversational coding-agent environment. I directed the work (concept, scope, case study, hackathon requirements).
