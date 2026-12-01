// Minimale MCP Apps-client (postMessage JSON-RPC, protocol 2026-01-26). Geen externe scripts.
const MCP = (() => {
  let seq = 0; const wacht = new Map(); const luister = {};
  const post = (m) => window.parent.postMessage(m, "*");
  const req = (method, params) => new Promise((ok, nee) => { const id = ++seq; wacht.set(id, { ok, nee }); post({ jsonrpc: "2.0", id, method, params }); });
  const meld = (method, params) => post({ jsonrpc: "2.0", method, params: params || {} });
  window.addEventListener("message", (e) => {
    const m = e.data; if (!m || m.jsonrpc !== "2.0") return;
    if (m.id !== undefined && !m.method) { const w = wacht.get(m.id); if (w) { wacht.delete(m.id); m.error ? w.nee(m.error) : w.ok(m.result); } return; }
    if (m.method === "ui/notifications/host-context-changed") thema(m.params);
    if (luister[m.method]) luister[m.method](m.params || {});
    if (m.id !== undefined && m.method) post({ jsonrpc: "2.0", id: m.id, result: {} });
  });
  function thema(ctx) {
    const t = (ctx && (ctx.theme || ctx.colorScheme)) || new URLSearchParams(location.search).get("t3-color-scheme")
      || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    document.documentElement.dataset.theme = t === "dark" ? "dark" : "light";
  }
  thema();
  function data(res) { // structuredContent of tekst -> object
    if (!res) return null;
    let d = res.structuredContent;
    if (d && Object.keys(d).length === 1 && "result" in d) d = d.result;
    if (d === undefined || d === null) { const t = (res.content || []).map((c) => c.text || "").join(""); try { d = JSON.parse(t); } catch { d = t; } }
    return d;
  }
  async function tool(name, args) {
    const r = await req("tools/call", { name, arguments: args || {} });
    if (r && r.isError) throw new Error((r.content || []).map((c) => c.text).join(" ") || "Tool mislukt");
    return data(r);
  }
  async function start() {
    const r = await req("ui/initialize", { protocolVersion: "2026-01-26", appInfo: { name: "windesheim", version: "1.0" },
      appCapabilities: { availableDisplayModes: ["inline", "fullscreen"] } });
    thema(r && r.hostContext); meld("ui/notifications/initialized");
    new ResizeObserver(() => meld("ui/notifications/size-changed", { height: Math.ceil(document.documentElement.scrollHeight) })).observe(document.body);
  }
  return { on: (m, f) => (luister[m] = f), tool, data, start, meld, req };
})();
const $ = (s, el = document) => el.querySelector(s);
const h = (tag, attrs = {}, ...kids) => { const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) { if (k === "class") e.className = v; else if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else if (v !== false && v != null) e.setAttribute(k, v === true ? "" : v); }
  for (const k of kids.flat()) if (k != null && k !== false) e.append(k.nodeType ? k : document.createTextNode(k)); return e; };
const dagen = (iso) => { if (!iso) return null; const d = new Date(iso.slice(0, 10) + "T00:00:00"); const n = new Date(); n.setHours(0, 0, 0, 0); return Math.round((d - n) / 864e5); };
const datumNL = (iso) => iso ? new Date(iso.slice(0, 10) + "T00:00:00").toLocaleDateString("nl-NL", { day: "numeric", month: "short" }) : "";
