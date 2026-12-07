"""Self-contained interactive HTML5 Canvas node-edge Knowledge Graph viewer.

Supports zoom, pan, node dragging, directional edges with visible labels,
inferred-edge styling, and click-to-inspect node and edge provenance panels.
"""

from __future__ import annotations

import json
from typing import Iterable

TYPE_COLORS = {
    "Equipment": "#1677ff",
    "Instrument": "#10b981",
    "Component": "#f59e0b",
    "ControlLoop": "#ec4899",
    "OffPageConnector": "#a855f7",
    "Boundary": "#ef4444",
    "PipeSegment": "#64748b",
}


def build_interactive_graph_html(
    kg,
    include_types: Iterable[str] = ("Equipment", "Instrument", "Component", "ControlLoop", "OffPageConnector", "Boundary"),
    include_edge_types: Iterable[str] = ("FEEDS", "FLOWS_TO", "MEASURES", "SIGNAL_TO", "ACTUATES", "MEMBER_OF", "CASCADES_TO", "TRIPS", "PART_OF"),
    height_px: int = 580,
) -> str:
    """Render a KnowledgeGraph as an interactive HTML/Canvas widget."""
    keep_types = set(include_types)
    keep_edges = set(include_edge_types)

    nodes_data = []
    node_ids = set()
    for n in kg.nodes:
        if n.type not in keep_types:
            continue
        node_ids.add(n.id)
        nodes_data.append(
            {
                "id": n.id,
                "label": n.label,
                "type": n.type,
                "kind": n.kind or "",
                "name": n.name or "",
                "confidence": round(n.confidence, 2),
                "sheets": n.sheets,
                "color": TYPE_COLORS.get(n.type, "#64748b"),
                "provenance": [p.model_dump(exclude_none=True) for p in n.provenance],
            }
        )

    edges_data = []
    for e in kg.edges:
        if e.type not in keep_edges:
            continue
        if e.source in node_ids and e.target in node_ids:
            inferred = bool(
                e.derived
                or e.attributes.get("flow_direction") == "inferred"
                or e.confidence < 0.7
            )
            edges_data.append(
                {
                    "id": e.id,
                    "source": e.source,
                    "target": e.target,
                    "type": e.type,
                    "confidence": round(e.confidence, 2),
                    "derived": e.derived,
                    "inferred": inferred,
                    "sheet": e.sheet or "",
                    "attributes": e.attributes,
                }
            )

    payload = json.dumps({"nodes": nodes_data, "edges": edges_data})

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8"/>
<style>
  body {{ margin:0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background:#0f172a; color:#e2e8f0; }}
  .wrap {{ display:flex; height:{height_px}px; border:1px solid #334155; border-radius:8px; overflow:hidden; }}
  .canvas-pane {{ flex:1; position:relative; background:#0b1120; }}
  canvas {{ width:100%; height:100%; display:block; cursor:grab; }}
  canvas:active {{ cursor:grabbing; }}
  .toolbar {{ position:absolute; top:10px; left:10px; display:flex; gap:6px; z-index:10; }}
  .btn {{ background:#1e293b; color:#e2e8f0; border:1px solid #475569; border-radius:6px; padding:4px 10px; font-size:12px; cursor:pointer; }}
  .btn:hover {{ background:#334155; }}
  .legend {{ position:absolute; bottom:10px; left:10px; background:rgba(15,23,42,0.88); border:1px solid #334155; border-radius:6px; padding:6px 10px; font-size:11px; display:flex; flex-wrap:wrap; gap:10px; }}
  .dot {{ display:inline-block; width:9px; height:9px; border-radius:50%; margin-right:4px; }}
  .inspector {{ width:300px; background:#111827; border-left:1px solid #334155; padding:12px; overflow-y:auto; font-size:12px; }}
  .inspector h3 {{ margin:0 0 8px 0; font-size:14px; color:#f8fafc; }}
  .kv {{ margin-bottom:6px; line-height:1.4; }}
  .k {{ color:#94a3b8; font-weight:600; }}
  .badge {{ display:inline-block; padding:2px 6px; border-radius:4px; font-size:11px; font-weight:600; background:#1e293b; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="canvas-pane">
    <div class="toolbar">
      <button class="btn" onclick="zoomBy(1.2)">+ Zoom</button>
      <button class="btn" onclick="zoomBy(0.8)">- Zoom</button>
      <button class="btn" onclick="fitView()">Fit</button>
      <span class="badge" id="statsBadge"></span>
    </div>
    <canvas id="kgCanvas"></canvas>
    <div class="legend">
      <span><i class="dot" style="background:#1677ff"></i>Equipment</span>
      <span><i class="dot" style="background:#10b981"></i>Instrument</span>
      <span><i class="dot" style="background:#f59e0b"></i>Component</span>
      <span><i class="dot" style="background:#ec4899"></i>ControlLoop</span>
      <span><i class="dot" style="background:#a855f7"></i>OffPage</span>
      <span><i class="dot" style="background:#ef4444"></i>Boundary</span>
    </div>
  </div>
  <div class="inspector" id="inspector">
    <h3>Graph Inspector</h3>
    <p style="color:#94a3b8;">Click any <b>node</b> or <b>edge</b> to inspect its entity details, confidence, and drawing provenance. Drag nodes to rearrange; scroll to zoom; drag background to pan.</p>
  </div>
</div>
<script>
const DATA = {payload};
const canvas = document.getElementById('kgCanvas');
const ctx = canvas.getContext('2d');
const inspector = document.getElementById('inspector');
document.getElementById('statsBadge').textContent = `${{DATA.nodes.length}} nodes · ${{DATA.edges.length}} edges`;

let width = 800, height = {height_px};
function resize() {{
  const rect = canvas.parentElement.getBoundingClientRect();
  width = rect.width || 800;
  height = rect.height || {height_px};
  canvas.width = width * devicePixelRatio;
  canvas.height = height * devicePixelRatio;
  ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
}}
resize();
window.addEventListener('resize', () => {{ resize(); draw(); }});

// Initialize positions in a deterministic grid/circle layout
const N = DATA.nodes.length;
const cols = Math.max(1, Math.ceil(Math.sqrt(N)));
const nodes = DATA.nodes.map((n, i) => {{
  const r = Math.floor(i / cols), c = i % cols;
  return {{ ...n, x: (c - cols / 2) * 140 + (r % 2) * 40, y: (r - cols / 2) * 110, vx: 0, vy: 0 }};
}});
const byId = Object.fromEntries(nodes.map(n => [n.id, n]));
const edges = DATA.edges.map(e => ({{ ...e, s: byId[e.source], t: byId[e.target] }})).filter(e => e.s && e.t);

// Simple force-directed layout warm-up
for (let step = 0; step < 120; step++) {{
  for (let i = 0; i < nodes.length; i++) {{
    for (let j = i + 1; j < nodes.length; j++) {{
      const dx = nodes[j].x - nodes[i].x, dy = nodes[j].y - nodes[i].y;
      const d2 = dx * dx + dy * dy + 100;
      const f = 3800 / d2;
      const d = Math.sqrt(d2);
      nodes[i].vx -= f * dx / d; nodes[i].vy -= f * dy / d;
      nodes[j].vx += f * dx / d; nodes[j].vy += f * dy / d;
    }}
  }}
  for (const e of edges) {{
    const dx = e.t.x - e.s.x, dy = e.t.y - e.s.y;
    const d = Math.sqrt(dx * dx + dy * dy) || 1;
    const f = (d - 150) * 0.04;
    e.s.vx += f * dx / d; e.s.vy += f * dy / d;
    e.t.vx -= f * dx / d; e.t.vy -= f * dy / d;
  }}
  for (const n of nodes) {{
    n.vx -= n.x * 0.005; n.vy -= n.y * 0.005;
    n.x += Math.max(-18, Math.min(18, n.vx * 0.5));
    n.y += Math.max(-18, Math.min(18, n.vy * 0.5));
    n.vx *= 0.6; n.vy *= 0.6;
  }}
}}

let camX = 0, camY = 0, zoom = 1;
let selectedNode = null, selectedEdge = null;
let dragNode = null, panStart = null;

function fitView() {{
  if (!nodes.length) return;
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  for (const n of nodes) {{
    minX = Math.min(minX, n.x); maxX = Math.max(maxX, n.x);
    minY = Math.min(minY, n.y); maxY = Math.max(maxY, n.y);
  }}
  const spanX = Math.max(200, maxX - minX + 140), spanY = Math.max(200, maxY - minY + 140);
  zoom = Math.min(1.5, Math.min(width / spanX, height / spanY));
  camX = (minX + maxX) / 2;
  camY = (minY + maxY) / 2;
  draw();
}}
function zoomBy(factor) {{ zoom = Math.max(0.15, Math.min(4, zoom * factor)); draw(); }}
function toWorld(sx, sy) {{ return [(sx - width / 2) / zoom + camX, (sy - height / 2) / zoom + camY]; }}

function draw() {{
  ctx.clearRect(0, 0, width, height);
  ctx.save();
  ctx.translate(width / 2, height / 2);
  ctx.scale(zoom, zoom);
  ctx.translate(-camX, -camY);

  // Edges
  for (const e of edges) {{
    const isSel = selectedEdge === e;
    ctx.beginPath();
    ctx.setLineDash(e.inferred ? [6, 4] : []);
    ctx.strokeStyle = isSel ? '#38bdf8' : (e.inferred ? '#f59e0b' : '#64748b');
    ctx.lineWidth = isSel ? 2.8 : 1.5;
    ctx.moveTo(e.s.x, e.s.y);
    ctx.lineTo(e.t.x, e.t.y);
    ctx.stroke();
    ctx.setLineDash([]);

    // Arrowhead
    const ang = Math.atan2(e.t.y - e.s.y, e.t.x - e.s.x);
    const r = 20;
    const ax = e.t.x - Math.cos(ang) * r, ay = e.t.y - Math.sin(ang) * r;
    ctx.beginPath();
    ctx.moveTo(ax, ay);
    ctx.lineTo(ax - 9 * Math.cos(ang - 0.35), ay - 9 * Math.sin(ang - 0.35));
    ctx.lineTo(ax - 9 * Math.cos(ang + 0.35), ay - 9 * Math.sin(ang + 0.35));
    ctx.closePath();
    ctx.fillStyle = ctx.strokeStyle;
    ctx.fill();

    // Edge label
    if (zoom > 0.45) {{
      const mx = (e.s.x + e.t.x) / 2, my = (e.s.y + e.t.y) / 2;
      ctx.font = '10px sans-serif';
      ctx.fillStyle = isSel ? '#7dd3fc' : '#94a3b8';
      ctx.textAlign = 'center';
      ctx.fillText(e.type, mx, my - 4);
    }}
  }}

  // Nodes
  for (const n of nodes) {{
    const isSel = selectedNode === n;
    ctx.beginPath();
    ctx.arc(n.x, n.y, 16, 0, Math.PI * 2);
    ctx.fillStyle = n.color;
    ctx.fill();
    ctx.lineWidth = isSel ? 3.5 : 1.5;
    ctx.strokeStyle = isSel ? '#ffffff' : '#0f172a';
    ctx.stroke();

    ctx.font = 'bold 11px sans-serif';
    ctx.fillStyle = '#f8fafc';
    ctx.textAlign = 'center';
    ctx.fillText(n.label, n.x, n.y + 28);
  }}
  ctx.restore();
}}

function showNode(n) {{
  const prov = (n.provenance || []).map(p => `Page ${{p.page}} (${{p.sheet}})${{p.bbox ? ' bbox ' + JSON.stringify(p.bbox) : ''}}`).join('<br/>') || 'None';
  inspector.innerHTML = `
    <h3>${{n.label}}</h3>
    <div class="kv"><span class="k">ID:</span> ${{n.id}}</div>
    <div class="kv"><span class="k">Type:</span> <span class="badge" style="background:${{n.color}};color:#fff">${{n.type}}</span></div>
    <div class="kv"><span class="k">Kind:</span> ${{n.kind || '-'}}</div>
    <div class="kv"><span class="k">Name:</span> ${{n.name || '-'}}</div>
    <div class="kv"><span class="k">Confidence:</span> ${{n.confidence}}</div>
    <div class="kv"><span class="k">Sheets:</span> ${{(n.sheets || []).join(', ') || '-'}}</div>
    <div class="kv"><span class="k">Provenance:</span><br/>${{prov}}</div>
  `;
}}

function showEdge(e) {{
  inspector.innerHTML = `
    <h3>${{e.type}}</h3>
    <div class="kv"><span class="k">Source:</span> ${{e.s.label}} (${{e.source}})</div>
    <div class="kv"><span class="k">Target:</span> ${{e.t.label}} (${{e.target}})</div>
    <div class="kv"><span class="k">Confidence:</span> ${{e.confidence}}</div>
    <div class="kv"><span class="k">Status:</span> ${{e.inferred ? 'Inferred / Derived' : 'Drawn'}}</div>
    <div class="kv"><span class="k">Sheet:</span> ${{e.sheet || '-'}}</div>
    <div class="kv"><span class="k">Attributes:</span><pre style="white-space:pre-wrap;color:#cbd5e1;">${{JSON.stringify(e.attributes, null, 2)}}</pre></div>
  `;
}}

function distToSeg(px, py, x1, y1, x2, y2) {{
  const l2 = (x2 - x1) ** 2 + (y2 - y1) ** 2;
  if (!l2) return Math.hypot(px - x1, py - y1);
  let t = ((px - x1) * (x2 - x1) + (py - y1) * (y2 - y1)) / l2;
  t = Math.max(0, Math.min(1, t));
  return Math.hypot(px - (x1 + t * (x2 - x1)), py - (y1 + t * (y2 - y1)));
}}

canvas.addEventListener('mousedown', ev => {{
  const rect = canvas.getBoundingClientRect();
  const [wx, wy] = toWorld(ev.clientX - rect.left, ev.clientY - rect.top);
  for (let i = nodes.length - 1; i >= 0; i--) {{
    const n = nodes[i];
    if (Math.hypot(wx - n.x, wy - n.y) <= 18) {{
      dragNode = n; selectedNode = n; selectedEdge = null;
      showNode(n); draw(); return;
    }}
  }}
  for (const e of edges) {{
    if (distToSeg(wx, wy, e.s.x, e.s.y, e.t.x, e.t.y) <= 8 / zoom) {{
      selectedEdge = e; selectedNode = null;
      showEdge(e); draw(); return;
    }}
  }}
  panStart = {{ x: ev.clientX, y: ev.clientY, cx: camX, cy: camY }};
}});

window.addEventListener('mousemove', ev => {{
  if (dragNode) {{
    const rect = canvas.getBoundingClientRect();
    const [wx, wy] = toWorld(ev.clientX - rect.left, ev.clientY - rect.top);
    dragNode.x = wx; dragNode.y = wy; draw();
  }} else if (panStart) {{
    camX = panStart.cx - (ev.clientX - panStart.x) / zoom;
    camY = panStart.cy - (ev.clientY - panStart.y) / zoom;
    draw();
  }}
}});

window.addEventListener('mouseup', () => {{ dragNode = null; panStart = null; }});
canvas.addEventListener('wheel', ev => {{
  ev.preventDefault();
  zoomBy(ev.deltaY < 0 ? 1.12 : 0.89);
}}, {{ passive: false }});

fitView();
</script>
</body>
</html>"""
