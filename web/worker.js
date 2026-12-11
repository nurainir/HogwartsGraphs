// Worker: runs the RelateDB engine (WebAssembly) off the page thread.
// OPFS is only available in a dedicated worker, so the database must live here.
import init, { RelateDb } from './relate/relate.js';
import { isWasmTrap } from './relate/trap.js';

const STORE = 'opfs://harry-potter-kg-v3';
const MAX_ROWS = 100;
const IDENT = /^[A-Za-z_][A-Za-z0-9_]{0,40}$/;
const READ = { readOnly: true }; // engine-enforced: a statement that writes is refused

let db = null;
let mode = '';

const parse = (json) => JSON.parse(json);

async function seed() {
  const script = await (await fetch('./harry_potter.cypher')).text();
  const envs = db.executeScript(script, null).map(parse);
  const bad = envs.find((e) => e.error);
  if (bad) throw new Error('Seed failed: ' + bad.error);
}

const count = () => parse(db.execute('MATCH (n:Entity) RETURN count(n) AS c', null)).rows[0].c;

const ready = (async () => {
  await init(); // loads relate_bg.wasm (relative to relate.js)
  try {
    db = await RelateDb.open(STORE);
    mode = 'OPFS (persisted in the browser)';
  } catch (err) {
    db = new RelateDb();
    mode = 'in-memory (OPFS unavailable)';
  }
  if (count() === 0) await seed();
  postMessage({ type: 'ready', mode, nodes: count() });
})().catch((err) => postMessage({ type: 'fatal', error: String(err && err.message || err) }));

// ---------- MCP-style read-only tools, run directly against the in-browser engine ----------
// Same names and semantics as the tools in kg_server.py (minus the write tools), so the
// browser agent behaves like the Python agent without any server.
const clamp = (v, lo, hi) => Math.max(lo, Math.min(Number.isFinite(+v) ? Math.trunc(+v) : lo, hi));
const ident = (v, kind) => {
  if (typeof v !== 'string' || !IDENT.test(v)) throw new Error(`Invalid ${kind}: ${JSON.stringify(v)}`);
  return v;
};

function q(query, params) {
  const env = parse(db.execute(query, params ? JSON.stringify(params) : null, READ));
  if (env.error) throw new Error(env.error);
  return env.rows;
}

const TOOLS = {
  get_schema: {
    description: 'Graph schema: labels, relationship types, node and relationship counts. Call this first.',
    parameters: { type: 'object', properties: {} },
    run: () => ({
      labels: q('CALL db.labels() YIELD label RETURN label ORDER BY label').map((r) => r.label),
      relationship_types: q('CALL db.relationshipTypes() YIELD relationshipType RETURN relationshipType ORDER BY relationshipType')
        .map((r) => r.relationshipType),
      nodes: q('MATCH (n) RETURN count(n) AS c')[0].c,
      relationships: q('MATCH ()-[r]->() RETURN count(r) AS c')[0].c,
    }),
  },
  get_entity: {
    description: 'Details of one entity: labels, properties and its number of relationships.',
    parameters: { type: 'object', properties: { name: { type: 'string' } }, required: ['name'] },
    run: ({ name }) => q(
      'MATCH (e:Entity {name: $name}) RETURN e.name AS name, labels(e) AS labels, ' +
      'properties(e) AS properties, COUNT { (e)--() } AS degree', { name })[0]
      || { error: `Entity ${JSON.stringify(name)} not found.` },
  },
  list_entities: {
    description: 'List entities, optionally filtered by label (type), e.g. Wizard, Spell, House.',
    parameters: { type: 'object', properties: { label: { type: 'string' }, limit: { type: 'integer' } } },
    run: ({ label, limit = 50 }) => q(
      `MATCH (e:Entity${label ? ':`' + ident(label, 'label') + '`' : ''}) ` +
      'RETURN e.name AS name, labels(e) AS labels ORDER BY name LIMIT $limit',
      { limit: clamp(limit, 1, MAX_ROWS) }),
  },
  get_neighbors: {
    description: 'Facts (triples) around an entity up to `depth` hops (max 3).',
    parameters: { type: 'object', properties: { name: { type: 'string' }, depth: { type: 'integer' }, limit: { type: 'integer' } }, required: ['name'] },
    run: ({ name, depth = 1, limit = 50 }) => q(
      `MATCH p = (e:Entity {name: $name})-[*1..${clamp(depth, 1, 3)}]-(:Entity) ` +
      'UNWIND relationships(p) AS r ' +
      'RETURN DISTINCT startNode(r).name AS source, type(r) AS relation, endNode(r).name AS target LIMIT $limit',
      { name, limit: clamp(limit, 1, MAX_ROWS) }),
  },
  find_path: {
    description: 'Shortest path (direction ignored) between two entities.',
    parameters: { type: 'object', properties: { source: { type: 'string' }, target: { type: 'string' }, max_hops: { type: 'integer' } }, required: ['source', 'target'] },
    run: ({ source, target, max_hops = 4 }) => q(
      'MATCH (a:Entity {name: $s}), (b:Entity {name: $t}) ' +
      `MATCH p = shortestPath((a)-[*..${clamp(max_hops, 1, 6)}]-(b)) ` +
      'RETURN [n IN nodes(p) | n.name] AS nodes, [r IN relationships(p) | type(r)] AS relations, length(p) AS hops',
      { s: source, t: target })[0] || { error: 'No path found (or entity not found).' },
  },
  list_relations: {
    description: 'List facts (triples) by relationship type. Family: CHILD_OF, MARRIED_TO, SIBLING_OF, COUSIN_OF, GODFATHER_OF; ' +
      'friendship: FRIEND_OF, ENEMY_OF; conflict: KILLED, DEFEATED. Without `relation`, all types. Relationship properties (e.g. `book`) are included.',
    parameters: { type: 'object', properties: { relation: { type: 'string' }, limit: { type: 'integer' } } },
    run: ({ relation, limit = 50 }) => q(
      `MATCH (a:Entity)-${relation ? '[r:`' + ident(relation, 'relationship type') + '`]' : '[r]'}->(b:Entity) ` +
      'RETURN a.name AS source, type(r) AS relation, b.name AS target, properties(r) AS properties ' +
      'ORDER BY relation, source LIMIT $limit', { limit: clamp(limit, 1, MAX_ROWS) }),
  },
  read_cypher: {
    description: 'Run a READ-ONLY Cypher query for complex questions. Use the :Entity label and the `name` property. ' +
      'Example: MATCH (p:Wizard)-[:MASTERS]->(m:Spell) RETURN p.name, m.name',
    parameters: { type: 'object', properties: { query: { type: 'string' } }, required: ['query'] },
    run: ({ query }) => {
      const s = String(query).trim().replace(/;+\s*$/, '');
      if (s.includes(';')) throw new Error('Only a single statement is allowed.');
      return q(s).slice(0, MAX_ROWS);
    },
  },
};

const toolSpecs = () => Object.entries(TOOLS).map(([name, t]) => ({
  type: 'function', function: { name, description: t.description, parameters: t.parameters },
}));

const handlers = {
  async run({ script }) {
    const envelopes = db.executeScript(script, null).map(parse);
    return { envelopes };
  },
  async graph() {
    const nodes = parse(db.execute(
      'MATCH (n:Entity) RETURN n.name AS name, labels(n) AS labels ORDER BY name', null)).rows;
    const edges = parse(db.execute(
      'MATCH (a:Entity)-[r]->(b:Entity) RETURN a.name AS source, type(r) AS rel, b.name AS target', null)).rows;
    return { nodes, edges };
  },
  async reset() {
    db.execute('MATCH (n) DETACH DELETE n', null);
    await seed();
    return { ok: true };
  },
  async toolSpecs() {
    return { specs: toolSpecs() };
  },
  async tool({ name, args }) {
    const t = TOOLS[name];
    if (!t) return { result: { error: `Unknown tool: ${name}` } };
    try {
      return { result: t.run(args || {}) };
    } catch (err) {
      if (isWasmTrap(err)) throw err;
      return { result: { error: String(err && err.message || err) } }; // returned to the LLM, not thrown
    }
  },
};

self.onmessage = async ({ data }) => {
  await ready;
  if (!db) return;
  const { id, type } = data;
  try {
    postMessage({ id, ...(await handlers[type](data)) });
  } catch (err) {
    const dead = isWasmTrap(err);
    postMessage({ id, error: (dead ? '[WASM engine crashed, reload the page] ' : '') + String(err && err.message || err) });
  }
};
