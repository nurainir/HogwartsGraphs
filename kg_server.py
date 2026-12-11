"""
Knowledge Graph MCP Server (RelateDB)
=====================================

A FastMCP server that keeps a knowledge graph in RelateDB (an embedded Cypher
graph database stored in a single `.rl` file). No separate database server is
needed: this MCP server opens the store file directly.

Important:
  * The stdio transport uses stdout for JSON-RPC -> never print() to stdout.
  * RelateDB allows one writer process per store. Run seed_harry_potter.py
    BEFORE starting the server, or set KG_READ_ONLY=true.

Environment variables:
    KG_STORE        ./harry_potter.rl   store file path (or :memory:)
    KG_READ_ONLY    false               true = open read-only (write tools are rejected)
    KG_MAX_ROWS     100                 max rows returned per tool
    KG_TIMEOUT_MS   10000               per-statement timeout (milliseconds)
    KG_TRANSPORT    stdio | streamable-http
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
from functools import lru_cache
from typing import Any

import relate
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

load_dotenv()

logging.basicConfig(
    stream=sys.stderr,
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s [kg-mcp] %(message)s",
)
log = logging.getLogger("kg-mcp")

STORE = os.getenv("KG_STORE", "./harry_potter.rl")
READ_ONLY = os.getenv("KG_READ_ONLY", "false").lower() in {"1", "true", "yes"}
MAX_ROWS = int(os.getenv("KG_MAX_ROWS", "100"))
TIMEOUT_MS = int(os.getenv("KG_TIMEOUT_MS", "10000"))

mcp = FastMCP(
    "knowledge-graph-relatedb",
    instructions=(
        "Knowledge graph server (RelateDB). Every node has the :Entity label and a "
        "unique `name` property; relations include family (CHILD_OF, MARRIED_TO, "
        "SIBLING_OF), friendship (FRIEND_OF) and killings (KILLED); extra labels "
        "(Wizard, Spell, ...) give the entity type. Call `get_schema` first, then use "
        "`get_neighbors`, `find_path`, `list_relations` or `read_cypher`. Do not invent "
        "facts: if the graph does not contain it, say it is unknown."
    ),
)

# --------------------------------------------------------------------------
# Connection (lazy, single connection, guarded by a lock)
# --------------------------------------------------------------------------
_lock = threading.Lock()
IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,40}$")


@lru_cache(maxsize=1)
def get_conn() -> relate.Connection:
    log.info("Opening store %s (read_only=%s)", STORE, READ_ONLY)
    conn = relate.connect(STORE, read_only=READ_ONLY)
    if TIMEOUT_MS > 0:
        conn.statement_timeout = TIMEOUT_MS / 1000
    return conn


def _jsonable(v: Any) -> Any:
    """Turn RelateDB Node/Relationship/Path objects into plain JSON structures."""
    if hasattr(v, "to_dict"):
        return _jsonable(v.to_dict())
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    return str(v)


def _run(query: str, params: dict[str, Any] | None = None, *, write: bool = False) -> list[dict]:
    """Run one Cypher statement; returns a list of dicts (JSON-safe)."""
    if write and READ_ONLY:
        raise PermissionError("Server is running read-only (KG_READ_ONLY=true).")
    with _lock:
        conn = get_conn()
        cur = conn.execute(query, params or {})
        rows = [_jsonable(dict(r)) for r in cur]
        if write:
            conn.flush()
    return rows


def _ident(value: str, kind: str) -> str:
    """Validate a label / relationship type (cannot be parameterized in Cypher)."""
    if not isinstance(value, str) or not IDENT_RE.match(value):
        raise ValueError(
            f"Invalid {kind}: {value!r}. Use letters/digits/underscore, "
            "starting with a letter/underscore, max 41 characters."
        )
    return value


def _clean_props(props: dict[str, Any] | None) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for key, val in (props or {}).items():
        _ident(key, "Property name")
        if key == "name":
            continue
        if isinstance(val, (str, int, float, bool)):
            clean[key] = val
        elif isinstance(val, list) and all(isinstance(x, (str, int, float, bool)) for x in val):
            clean[key] = val
        else:
            raise ValueError(f"Value of property {key!r} must be a primitive or a list of primitives.")
    return clean


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(int(value), high))


# --------------------------------------------------------------------------
# Tools: write
# --------------------------------------------------------------------------
@mcp.tool()
def add_entity(name: str, label: str = "Concept", properties: dict | None = None) -> dict:
    """Add or update an entity (idempotent).

    Args:
        name: Unique entity name, e.g. "Harry Potter".
        label: Entity type, e.g. Wizard, Spell, Location.
        properties: Extra properties (primitive values), e.g. {"house": "Gryffindor"}.
    """
    label = _ident(label, "Label")
    return _run(
        f"MERGE (e:Entity {{name: $name}}) SET e:`{label}` SET e += $props "
        "RETURN e.name AS name, labels(e) AS labels",
        {"name": name.strip(), "props": _clean_props(properties)},
        write=True,
    )[0]


@mcp.tool()
def add_relation(source: str, relation: str, target: str, properties: dict | None = None) -> dict:
    """Connect two entities: (source)-[RELATION]->(target). Idempotent.

    Entities that do not exist yet are created (base label :Entity).

    Args:
        source: Name of the source entity.
        relation: Relationship type, e.g. "friend of" (automatically becomes FRIEND_OF).
        target: Name of the target entity.
        properties: Optional relationship properties, e.g. {"since": 1995}.
    """
    rel = _ident(re.sub(r"\s+", "_", relation.strip()).upper(), "Tipe relasi")
    return _run(
        "MERGE (a:Entity {name: $s}) MERGE (b:Entity {name: $t}) "
        f"MERGE (a)-[r:`{rel}`]->(b) SET r += $props "
        "RETURN a.name AS source, type(r) AS relation, b.name AS target",
        {"s": source.strip(), "t": target.strip(), "props": _clean_props(properties)},
        write=True,
    )[0]


# --------------------------------------------------------------------------
# Tools: read
# --------------------------------------------------------------------------
@mcp.tool()
def get_entity(name: str) -> dict:
    """Details of one entity: labels, properties and its number of relationships."""
    rows = _run(
        "MATCH (e:Entity {name: $name}) "
        "RETURN e.name AS name, labels(e) AS labels, properties(e) AS properties, "
        "COUNT { (e)--() } AS degree",
        {"name": name},
    )
    return rows[0] if rows else {"error": f"Entity {name!r} not found."}


@mcp.tool()
def list_entities(label: str | None = None, limit: int = 50) -> list[dict]:
    """List entities, optionally filtered by label (type)."""
    limit = _clamp(limit, 1, MAX_ROWS)
    if label:
        label = _ident(label, "Label")
        q = (f"MATCH (e:Entity:`{label}`) RETURN e.name AS name, labels(e) AS labels "
             "ORDER BY name LIMIT $limit")
    else:
        q = "MATCH (e:Entity) RETURN e.name AS name, labels(e) AS labels ORDER BY name LIMIT $limit"
    return _run(q, {"limit": limit})


@mcp.tool()
def get_neighbors(name: str, depth: int = 1, limit: int = 50) -> list[dict]:
    """Facts (triples) around an entity up to `depth` hops (max 3)."""
    depth = _clamp(depth, 1, 3)
    limit = _clamp(limit, 1, MAX_ROWS)
    return _run(
        f"MATCH p = (e:Entity {{name: $name}})-[*1..{depth}]-(:Entity) "
        "UNWIND relationships(p) AS r "
        "RETURN DISTINCT startNode(r).name AS source, type(r) AS relation, "
        "endNode(r).name AS target LIMIT $limit",
        {"name": name, "limit": limit},
    )


@mcp.tool()
def find_path(source: str, target: str, max_hops: int = 4) -> dict:
    """Shortest path (direction ignored) between two entities."""
    max_hops = _clamp(max_hops, 1, 6)
    rows = _run(
        "MATCH (a:Entity {name: $s}), (b:Entity {name: $t}) "
        f"MATCH p = shortestPath((a)-[*..{max_hops}]-(b)) "
        "RETURN [n IN nodes(p) | n.name] AS nodes, "
        "[r IN relationships(p) | type(r)] AS relations, length(p) AS hops",
        {"s": source, "t": target},
    )
    return rows[0] if rows else {"error": "No path found (or entity not found)."}


@mcp.tool()
def list_relations(relation: str | None = None, limit: int = 50) -> list[dict]:
    """List facts (triples) by relationship type.

    Example types: CHILD_OF, MARRIED_TO, SIBLING_OF (family); FRIEND_OF,
    ENEMY_OF (friendship/rivalry); KILLED, DEFEATED (conflict).
    Without `relation` all types are returned. Relationship properties
    (e.g. `book`) are included.
    """
    limit = _clamp(limit, 1, MAX_ROWS)
    pattern = f"[r:`{_ident(relation, 'Tipe relasi')}`]" if relation else "[r]"
    return _run(
        f"MATCH (a:Entity)-{pattern}->(b:Entity) "
        "RETURN a.name AS source, type(r) AS relation, b.name AS target, properties(r) AS properties "
        "ORDER BY relation, source LIMIT $limit",
        {"limit": limit},
    )


@mcp.tool()
def read_cypher(query: str, parameters: dict | None = None) -> list[dict]:
    """Run a READ-ONLY Cypher query for complex questions.

    Use the :Entity label and the `name` property. Results are capped at MAX_ROWS rows.
    Example: MATCH (p:Wizard)-[:MASTERS]->(m:Spell) RETURN p.name, m.name
    """
    q = query.strip().rstrip(";")
    if ";" in q:
        raise ValueError("Only a single statement is allowed.")
    with _lock:
        # classify() does not execute; query_type: r=read, w/rw=write, s=schema.
        qtype = get_conn().classify(q).query_type
    if qtype != "r":
        raise PermissionError(f"Only read queries are allowed (detected: {qtype!r}).")
    return _run(q, parameters)[:MAX_ROWS]


@mcp.tool()
def get_schema() -> dict:
    """Graph schema: labels, relationship types, node and relationship counts. Call this first."""
    labels = [r["label"] for r in _run("CALL db.labels() YIELD label RETURN label ORDER BY label")]
    rels = [r["relationshipType"] for r in _run(
        "CALL db.relationshipTypes() YIELD relationshipType RETURN relationshipType ORDER BY relationshipType")]
    nodes = _run("MATCH (n) RETURN count(n) AS c")[0]["c"]
    edges = _run("MATCH ()-[r]->() RETURN count(r) AS c")[0]["c"]
    return {"labels": labels, "relationship_types": rels, "nodes": nodes, "relationships": edges}


# --------------------------------------------------------------------------
# Resource & Prompt
# --------------------------------------------------------------------------
@mcp.resource("kg://schema")
def schema_resource() -> str:
    """Graph schema as JSON."""
    return json.dumps(get_schema(), ensure_ascii=False)


@mcp.prompt()
def analyze_entity(name: str) -> str:
    """Prompt template: analyze one entity based on the graph."""
    return (
        f"Use get_entity and get_neighbors (depth 2) for the entity '{name}'. "
        "Summarize who/what this entity is, what it is connected to, and through which "
        "relations. State only facts that are in the graph."
    )


if __name__ == "__main__":
    transport = os.getenv("KG_TRANSPORT", "stdio")
    log.info("Starting server (transport=%s, store=%s, read_only=%s)", transport, STORE, READ_ONLY)
    mcp.run(transport=transport)
