// Page: UI + graph visualization. The RelateDB engine lives in worker.js.
import { initAgent } from './agent.js';
const $ = (s) => document.querySelector(s);
const NS = 'http://www.w3.org/2000/svg';

// ---------- talking to the worker ----------
const worker = new Worker('./worker.js', { type: 'module' });
let seq = 0;
const pending = new Map();
const call = (msg) => new Promise((resolve, reject) => {
  const id = ++seq;
  pending.set(id, { resolve, reject });
  worker.postMessage({ id, ...msg });
});

worker.onmessage = ({ data }) => {
  if (data.type === 'ready') return onReady(data);
  if (data.type === 'fatal') return fatal(data.error);
  const p = pending.get(data.id);
  if (!p) return;
  pending.delete(data.id);
  data.error ? p.reject(new Error(data.error)) : p.resolve(data);
};
worker.onerror = (e) => fatal(e.message || 'Worker failed to load. Serve this folder over HTTP (not file://).');

function fatal(msg) {
  $('#dot').className = 'dot err';
  $('#stText').textContent = 'failed';
  const el = $('#fatal');
  el.style.display = 'block';
  el.textContent = 'Failed to load the RelateDB WASM engine: ' + msg;
}

// ---------- example queries (equivalent to the tools in kg_server.py) ----------
const PRESETS = [
  { tool: 'get_schema', title: 'Labels & relationships',
    q: 'CALL db.relationshipTypes() YIELD relationshipType RETURN relationshipType ORDER BY relationshipType' },
  { tool: 'list_relations', title: 'Who killed whom',
    q: `MATCH (a:Entity)-[r:KILLED]->(b:Entity)
RETURN a.name AS killer, b.name AS victim, r.book AS book, r.period AS period
ORDER BY book` },
  { tool: 'get_neighbors', title: "Harry Potter's family",
    q: `MATCH (h:Entity {name: "Harry Potter"})-[r:CHILD_OF|MARRIED_TO|GODFATHER_OF]-(x:Entity)
RETURN type(r) AS relation, x.name AS name ORDER BY relation` },
  { tool: 'list_relations', title: "Harry's friends",
    q: `MATCH (:Entity {name: "Harry Potter"})-[:FRIEND_OF]-(t:Entity)
RETURN t.name AS friend ORDER BY friend` },
  { tool: 'read_cypher', title: "Killers of Harry's parents (2 hops)",
    q: `MATCH (k:Entity)-[m:KILLED]->(v:Entity)<-[:CHILD_OF]-(:Entity {name: "Harry Potter"})
RETURN k.name AS killer, v.name AS victim, m.period AS period` },
  { tool: 'read_cypher', title: "Killers of Harry's loved ones (family + friends)",
    q: `MATCH (:Entity {name: "Harry Potter"})-[r:CHILD_OF|GODFATHER_OF|FRIEND_OF|MARRIED_TO]-(o:Entity)<-[:KILLED]-(k:Entity)
RETURN DISTINCT type(r) AS relation, o.name AS victim, k.name AS killer` },
  { tool: 'read_cypher', title: 'DA members who master the Patronus',
    q: `MATCH (p:Wizard)-[:MEMBER_OF]->(:Organization {name: "Dumbledore's Army"}),
      (p)-[:MASTERS]->(:Spell {name: "Expecto Patronum"})
RETURN p.name AS wizard` },
  { tool: 'find_path', title: 'Path Draco → Patronus',
    q: `MATCH (a:Entity {name: "Draco Malfoy"}), (b:Entity {name: "Expecto Patronum"})
MATCH p = shortestPath((a)-[*..4]-(b))
RETURN [n IN nodes(p) | n.name] AS nodes, [r IN relationships(p) | type(r)] AS relations, length(p) AS hops` },
  { tool: 'add_relation', title: 'Add friendship: Luna → Ginny',
    q: `MATCH (a:Entity {name: "Luna Lovegood"}), (b:Entity {name: "Ginny Weasley"})
MERGE (a)-[r:\`FRIEND_OF\`]->(b)
RETURN a.name AS source, type(r) AS relation, b.name AS target` },
];

function neighborsQuery(name, depth = 1) {
  const n = name.replace(/\\/g, '\\\\').replace(/"/g, '\\"');
  return `MATCH p = (e:Entity {name: "${n}"})-[*1..${depth}]-(:Entity)
UNWIND relationships(p) AS r
RETURN DISTINCT startNode(r).name AS source, type(r) AS relation, endNode(r).name AS target`;
}

for (const p of PRESETS) {
  const b = document.createElement('button');
  b.className = 'chip';
  b.innerHTML = `<b>${p.tool}</b>`;
  b.append(p.title);
  b.onclick = () => { $('#editor').value = p.q; run(); };
  $('#chips').append(b);
}

// ---------- relationship categories (colors & filters) ----------
const CATS = {
  family:   { label: 'Family', color: '#2f9e6f',
              rels: ['CHILD_OF', 'SIBLING_OF', 'MARRIED_TO', 'COUSIN_OF', 'GODFATHER_OF'] },
  friends:  { label: 'Friends', color: '#3b82f6', rels: ['FRIEND_OF'] },
  conflict: { label: 'Conflict', color: '#e5484d', rels: ['KILLED', 'DEFEATED', 'ENEMY_OF'] },
  other:    { label: 'Other', color: '#8892a6', rels: [] },
};
const relCat = (rel) => Object.keys(CATS).find((k) => CATS[k].rels.includes(rel)) || 'other';
const activeCats = new Set(Object.keys(CATS));

function buildFilters() {
  const box = $('#filters');
  box.replaceChildren();
  for (const [k, c] of Object.entries(CATS)) {
    const b = document.createElement('button');
    b.className = 'chip on'; b.dataset.k = k;
    b.innerHTML = `<i style="background:${c.color}"></i>${c.label}`;
    b.onclick = () => {
      activeCats.has(k) ? activeCats.delete(k) : activeCats.add(k);
      b.classList.toggle('on', activeCats.has(k));
      paint();
    };
    box.append(b);
  }
}

// ---------- colors & legend ----------
const COLORS = { Wizard: '#4f8cff', House: '#e8a33d', Organization: '#8e6bd8', Spell: '#1fb5a0',
                 Creature: '#e5594f', Location: '#7a9a3f' };
const colorOf = (n) => COLORS[n.label] || '#8892a6';
const primaryLabel = (labels) => labels.find((l) => l !== 'Entity') || 'Entity';

// ---------- graph: simple force-directed layout ----------
let nodes = [], links = [], hl = new Set(), raf = 0, ticks = 0;
const svg = $('#svg'), gE = $('#edges'), gN = $('#nodes');
const size = () => { const r = svg.getBoundingClientRect(); return [r.width || 600, r.height || 400]; };

function setGraph(data) {
  const old = new Map(nodes.map((n) => [n.name, n]));
  const [w, h] = size();
  nodes = data.nodes.map((n) => {
    const o = old.get(n.name);
    return o ? Object.assign(o, { label: primaryLabel(n.labels)})
             : { name: n.name, label: primaryLabel(n.labels), x: w / 2 + (Math.random() - .5) * 200,
                 y: h / 2 + (Math.random() - .5) * 200, vx: 0, vy: 0 };
  });
  const idx = new Map(nodes.map((n) => [n.name, n]));
  links = data.edges.filter((e) => idx.has(e.source) && idx.has(e.target))
                    .map((e) => ({ s: idx.get(e.source), t: idx.get(e.target), rel: e.rel }));
  $('#graphInfo').textContent = `${nodes.length} nodes · ${links.length} relationships`;
  const used = [...new Set(nodes.map((n) => n.label))];
  $('#legend').innerHTML = used.map((l) => `<span><i style="background:${COLORS[l] || '#8892a6'}"></i>${l}</span>`).join('');
  build();
  kick(700);
}

function build() {
  gE.replaceChildren(); gN.replaceChildren();
  for (const l of links) {
    const g = document.createElementNS(NS, 'g'); g.setAttribute('class', 'edge');
    const ln = document.createElementNS(NS, 'line'); ln.setAttribute('marker-end', 'url(#arrow)');
    const tx = document.createElementNS(NS, 'text'); tx.textContent = l.rel;
    l.cat = relCat(l.rel); ln.style.stroke = CATS[l.cat].color; ln.style.strokeOpacity = l.cat === 'conflict' ? .9 : .5; ln.style.strokeWidth = l.cat === 'conflict' ? 2 : 1.4;
    g.append(ln, tx); gE.append(g); l.el = { g, ln, tx };
  }
  for (const n of nodes) {
    const g = document.createElementNS(NS, 'g'); g.setAttribute('class', 'node');
    const c = document.createElementNS(NS, 'circle'); c.setAttribute('r', 13); c.setAttribute('fill', colorOf(n));
    const t = document.createElementNS(NS, 'text'); t.setAttribute('dy', 26); t.textContent = n.name;
    g.append(c, t); gN.append(g); n.el = g;
    drag(g, n);
  }
  paint();
}

function paint() {
  const [w] = size();
  for (const n of nodes) {
    n.el.setAttribute('transform', `translate(${n.x},${n.y})`);
    n.el.classList.toggle('hl', hl.has(n.name));
    n.el.classList.toggle('dim', hl.size > 0 && !hl.has(n.name));
  }
  for (const l of links) {
    const dx = l.t.x - l.s.x, dy = l.t.y - l.s.y, d = Math.hypot(dx, dy) || 1;
    const ux = dx / d, uy = dy / d, r = 15;
    l.el.ln.setAttribute('x1', l.s.x + ux * r); l.el.ln.setAttribute('y1', l.s.y + uy * r);
    l.el.ln.setAttribute('x2', l.t.x - ux * r); l.el.ln.setAttribute('y2', l.t.y - uy * r);
    l.el.tx.setAttribute('x', (l.s.x + l.t.x) / 2); l.el.tx.setAttribute('y', (l.s.y + l.t.y) / 2 - 3);
    const on = hl.has(l.s.name) && hl.has(l.t.name);
    l.el.g.style.display = activeCats.has(l.cat) ? '' : 'none';
    // relationship labels only for highlighted or conflict edges, to keep the graph readable
    l.el.tx.style.display = (on || (hl.size === 0 && l.cat === 'conflict')) ? '' : 'none';
    l.el.g.classList.toggle('dim', hl.size > 0 && !on);
  }
}

function step() {
  const [w, h] = size();
  for (const a of nodes) {
    for (const b of nodes) {            // repulsion
      if (a === b) continue;
      let dx = a.x - b.x, dy = a.y - b.y, d2 = dx * dx + dy * dy + 0.01;
      const f = 26000 / d2, d = Math.sqrt(d2);
      a.vx += (dx / d) * f; a.vy += (dy / d) * f;
    }
    a.vx += (w / 2 - a.x) * 0.006; a.vy += (h / 2 - a.y) * 0.006;  // gravity towards the center
  }
  for (const l of links) {              // springs
    const dx = l.t.x - l.s.x, dy = l.t.y - l.s.y, d = Math.hypot(dx, dy) || 1, k = (d - 210) * 0.014;
    l.s.vx += (dx / d) * k; l.s.vy += (dy / d) * k; l.t.vx -= (dx / d) * k; l.t.vy -= (dy / d) * k;
  }
  for (const n of nodes) {
    if (n.fixed) { n.vx = n.vy = 0; continue; }
    n.vx *= 0.82; n.vy *= 0.82;
    n.x = Math.min(w - 60, Math.max(60, n.x + n.vx)); n.y = Math.min(h - 40, Math.max(30, n.y + n.vy));
  }
}
function kick(n) {
  ticks = Math.max(ticks, n);
  if (!raf) raf = requestAnimationFrame(loop);
}
function loop() {
  raf = 0;
  for (let i = 0; i < 2; i++) step();
  paint();
  if (--ticks > 0) raf = requestAnimationFrame(loop);
}

function drag(g, n) {
  g.addEventListener('pointerdown', (e) => {
    g.setPointerCapture(e.pointerId); n.fixed = true; n.moved = false; kick(200);
    const move = (ev) => {
      const r = svg.getBoundingClientRect(); n.x = ev.clientX - r.left; n.y = ev.clientY - r.top;
      n.moved = true; kick(120);
    };
    const up = () => {
      g.removeEventListener('pointermove', move); g.removeEventListener('pointerup', up);
      n.fixed = false;
      if (!n.moved) { $('#editor').value = neighborsQuery(n.name, 1); run(); }
    };
    g.addEventListener('pointermove', move); g.addEventListener('pointerup', up);
  });
}

// ---------- running queries ----------
let busy = false;
const fmt = (v) => (v !== null && typeof v === 'object') ? JSON.stringify(v) : String(v);

function collectNames(rows) {
  const names = new Set(nodes.map((n) => n.name));
  const out = new Set();
  const walk = (v) => {
    if (typeof v === 'string') { if (names.has(v)) out.add(v); }
    else if (Array.isArray(v)) v.forEach(walk);
    else if (v && typeof v === 'object') Object.values(v).forEach(walk);
  };
  rows.forEach(walk);
  return out;
}

function renderEnvelope(env, ms) {
  const box = $('#result'); box.replaceChildren();
  if (env.error) {
    const d = document.createElement('div'); d.className = 'msg err'; d.textContent = env.error; box.append(d);
    $('#meta').textContent = 'error';
    return;
  }
  if (!env.columns.length) {
    const d = document.createElement('div'); d.className = 'msg';
    const s = Object.entries(env.stats || {}).filter(([, v]) => v).map(([k, v]) => `${k}: ${v}`).join(', ');
    d.textContent = 'Done. ' + (s || 'No changes.'); box.append(d);
  } else {
    const t = document.createElement('table');
    const hr = t.createTHead().insertRow();
    env.columns.forEach((c) => { const th = document.createElement('th'); th.textContent = c; hr.append(th); });
    const tb = t.createTBody();
    env.rows.forEach((r) => {
      const tr = tb.insertRow();
      env.columns.forEach((c) => { tr.insertCell().textContent = fmt(r[c]); });
    });
    box.append(t);
    if (!env.rows.length) { const d = document.createElement('div'); d.className = 'msg'; d.textContent = '0 rows.'; box.append(d); }
  }
  const eng = typeof env.elapsed_ms === 'number' ? ` · engine ${env.elapsed_ms.toFixed(2)} ms` : '';
  $('#meta').textContent = `${env.rows.length} rows${eng} · total ${ms.toFixed(0)} ms`;
}

async function refreshGraph() { setGraph(await call({ type: 'graph' })); }

async function run() {
  if (busy) return;
  const script = $('#editor').value.trim();
  if (!script) return;
  busy = true; $('#runBtn').disabled = true;
  const t0 = performance.now();
  try {
    const { envelopes } = await call({ type: 'run', script });
    const env = envelopes.find((e) => e.error) || envelopes[envelopes.length - 1];
    if (!env) { $('#result').textContent = 'Empty script.'; return; }
    renderEnvelope(env, performance.now() - t0);
    await refreshGraph();
    hl = env.error ? new Set() : collectNames(env.rows);
    paint();
  } catch (err) {
    renderEnvelope({ error: err.message, columns: [], rows: [] }, 0);
  } finally {
    busy = false; $('#runBtn').disabled = false;
  }
}

$('#runBtn').onclick = run;
$('#editor').addEventListener('keydown', (e) => { if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') run(); });
$('#resetBtn').onclick = async () => {
  $('#resetBtn').disabled = true;
  try { await call({ type: 'reset' }); hl = new Set(); await refreshGraph(); $('#result').replaceChildren(); $('#meta').textContent = 'graph reset'; }
  catch (err) { renderEnvelope({ error: err.message, columns: [], rows: [] }, 0); }
  finally { $('#resetBtn').disabled = false; }
};
window.addEventListener('resize', () => kick(60));

async function onReady({ mode, nodes: n }) {
  $('#dot').className = 'dot ok';
  $('#stText').textContent = 'RelateDB WASM ready';
  $('#stCount').textContent = 'storage: ' + mode;
  $('#runBtn').disabled = false; $('#resetBtn').disabled = false;
  buildFilters();
  agent.enable();
  $('#editor').value = PRESETS[1].q;
  await refreshGraph();
  await run();
}

// ---------- tabs + in-browser AI agent (OpenRouter) ----------
function showTab(which) {
  const agentOn = which === 'agent';
  $('#cypherPane').hidden = agentOn; $('#agentPane').hidden = !agentOn;
  $('#tabCypher').classList.toggle('on', !agentOn); $('#tabAgent').classList.toggle('on', agentOn);
}
$('#tabCypher').onclick = () => showTab('cypher');
$('#tabAgent').onclick = () => showTab('agent');

const agent = initAgent({
  $, call,
  onResult: (result) => { hl = collectNames([result]); paint(); }, // highlight what the agent just read
});
