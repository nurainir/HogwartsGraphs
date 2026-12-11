// In-browser AI agent: an LLM via OpenRouter + the knowledge graph tools running on the
// RelateDB WASM engine (see TOOLS in worker.js). No backend: the browser calls
// https://openrouter.ai/api/v1 directly with a user-supplied key (kept only in memory).
//
// The tools mirror the MCP tools of kg_server.py. They are invoked in-process rather than
// over JSON-RPC, so this demonstrates the tool-use pattern, not the MCP wire protocol.

const OPENROUTER_URL = 'https://openrouter.ai/api/v1/chat/completions';
const MAX_STEPS = 8;

const SYSTEM =
  'You answer questions about the Harry Potter world ONLY from the knowledge graph reachable ' +
  'through the provided tools (relations: family, friendship, killings, houses, spells). ' +
  'Start with get_schema if needed; use list_relations for one relationship type, ' +
  'get_neighbors / find_path to explore, and read_cypher for complex queries. ' +
  'If the graph does not contain the answer, say it is unknown. Answer concisely.';

export function initAgent({ $, call, onResult }) {
  const chat = $('#chat');
  const askBox = $('#ask');
  const askBtn = $('#askBtn');
  let history = [{ role: 'system', content: SYSTEM }];
  let specs = null;
  let busy = false;

  const add = (cls, text) => {
    const d = document.createElement('div');
    d.className = 'bub ' + cls;
    d.textContent = text;
    chat.append(d);
    chat.scrollTop = chat.scrollHeight;
    return d;
  };

  function addCall(name, args, result) {
    const d = document.createElement('details');
    d.className = 'call';
    const s = document.createElement('summary');
    s.textContent = `${name}(${JSON.stringify(args)})`;
    const pre = document.createElement('pre');
    const txt = JSON.stringify(result, null, 1);
    pre.textContent = txt.length > 4000 ? txt.slice(0, 4000) + '\n…' : txt;
    d.append(s, pre);
    chat.append(d);
    chat.scrollTop = chat.scrollHeight;
  }

  async function complete(key, model, messages) {
    const res = await fetch(OPENROUTER_URL, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${key}`,
        'Content-Type': 'application/json',
        'X-Title': 'Harry Potter Knowledge Graph (RelateDB WASM)',
      },
      body: JSON.stringify({ model, messages, tools: specs }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok || body.error) {
      const m = (body.error && (body.error.message || JSON.stringify(body.error))) || res.statusText;
      throw new Error(`OpenRouter ${res.status}: ${m}`);
    }
    const msg = body.choices && body.choices[0] && body.choices[0].message;
    if (!msg) throw new Error('OpenRouter returned no message.');
    return msg;
  }

  async function ask(question) {
    const key = $('#apiKey').value.trim();
    const model = $('#model').value.trim() || 'google/gemini-3-flash-preview';
    if (!key) { add('err', 'Enter your OpenRouter API key first.'); return; }
    if (!specs) specs = (await call({ type: 'toolSpecs' })).specs;

    add('user', question);
    history.push({ role: 'user', content: question });

    for (let step = 0; step < MAX_STEPS; step++) {
      const msg = await complete(key, model, history);
      history.push({ role: 'assistant', content: msg.content ?? null, ...(msg.tool_calls ? { tool_calls: msg.tool_calls } : {}) });
      if (!msg.tool_calls || !msg.tool_calls.length) {
        add('bot', msg.content || '(empty answer)');
        return;
      }
      for (const tc of msg.tool_calls) {
        let args = {};
        try { args = JSON.parse(tc.function.arguments || '{}'); } catch { /* malformed JSON from the model */ }
        const { result } = await call({ type: 'tool', name: tc.function.name, args });
        addCall(tc.function.name, args, result);
        onResult(result);
        history.push({ role: 'tool', tool_call_id: tc.id, content: JSON.stringify(result) });
      }
    }
    add('err', 'Step limit reached without a final answer.');
  }

  async function submit() {
    const q = askBox.value.trim();
    if (!q || busy) return;
    busy = true; askBtn.disabled = true; askBox.value = '';
    try { await ask(q); }
    catch (err) { add('err', String(err && err.message || err)); }
    finally { busy = false; askBtn.disabled = false; askBox.focus(); }
  }

  askBtn.onclick = submit;
  askBox.addEventListener('keydown', (e) => { if (e.key === 'Enter') submit(); });
  return { enable() { askBtn.disabled = false; } };
}
