"""Interactive SVG + Pan/Zoom P&ID Drawing Workspace Component."""

from __future__ import annotations

import base64
import html
import json
from pathlib import Path
from typing import Any


TYPE_COLORS = {
    "Equipment": "#14B8A6",
    "Instrument": "#38BDF8",
    "Component": "#F59E0B",
    "OffPageConnector": "#A855F7",
    "Boundary": "#EF4444",
}


def _img_to_data_uri(img_path: Path | None) -> str:
    if not img_path or not img_path.exists():
        return ""
    data = base64.b64encode(img_path.read_bytes()).decode("ascii")
    return f"data:image/png;base64,{data}"


def build_interactive_pid_html(
    kg: Any,
    page_no: int = 1,
    img_path: Path | None = None,
    visible_types: set[str] | None = None,
    show_edges: bool = True,
    show_reference: bool = True,
    highlight_tag: str = "",
    height_px: int = 660,
) -> str:
    """Return an interactive HTML/SVG P&ID canvas with pan, zoom, hover tooltips, and click selection."""
    if visible_types is None:
        visible_types = {"Equipment", "Instrument", "Component", "OffPageConnector", "Boundary"}

    w, h = 1200, 800
    bg_uri = _img_to_data_uri(img_path) if show_reference else ""

    nodes_data = []
    coords: dict[str, tuple[float, float]] = {}
    for n in kg.nodes:
        if n.type in ("Plant", "Sheet", "PipeSegment") or n.type not in visible_types:
            continue
        cx, cy = None, None
        x0, y0, x1, y1 = 0.0, 0.0, 0.0, 0.0
        for p in getattr(n, "provenance", []) or []:
            if getattr(p, "page", None) == page_no and getattr(p, "bbox", None):
                x0, y0, x1, y1 = p.bbox
                cx = ((x0 + x1) / 2.0) * w
                cy = ((y0 + y1) / 2.0) * h
                break
        if cx is None:
            hv = abs(hash(n.id))
            cx = 90.0 + (hv % (w - 180))
            cy = 90.0 + ((hv // 800) % (h - 180))
            bw, bh = 44.0, 28.0
        else:
            bw = max(28.0, (x1 - x0) * w)
            bh = max(20.0, (y1 - y0) * h)

        coords[n.id] = (cx, cy)
        nodes_data.append(
            {
                "id": n.id,
                "label": n.label,
                "type": n.type,
                "kind": n.kind or "",
                "confidence": round(float(n.confidence), 2),
                "cx": round(cx, 1),
                "cy": round(cy, 1),
                "bw": round(bw, 1),
                "bh": round(bh, 1),
                "color": TYPE_COLORS.get(n.type, "#94A3B8"),
                "highlight": bool(highlight_tag and highlight_tag.lower() in n.label.lower()),
            }
        )

    edges_data = []
    if show_edges:
        for e in kg.edges:
            if e.source in coords and e.target in coords:
                x1, y1 = coords[e.source]
                x2, y2 = coords[e.target]
                edges_data.append(
                    {
                        "source": e.source,
                        "target": e.target,
                        "type": e.type,
                        "x1": round(x1, 1),
                        "y1": round(y1, 1),
                        "x2": round(x2, 1),
                        "y2": round(y2, 1),
                    }
                )

    nodes_json = json.dumps(nodes_data)
    edges_json = json.dumps(edges_data)
    bg_tag = f'<image href="{bg_uri}" x="0" y="0" width="{w}" height="{h}" opacity="0.35" preserveAspectRatio="xMidYMid meet" />' if bg_uri else ""

    return f"""
<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<style>
  body {{ margin: 0; background: #0B1120; color: #F8FAFC; font-family: Inter, Segoe UI, sans-serif; overflow: hidden; }}
  .toolbar {{
    display: flex; align-items: center; justify-content: space-between;
    padding: 6px 12px; background: #0F172A; border-bottom: 1px solid #1E293B; font-size: 12px;
  }}
  .toolbar-group {{ display: flex; gap: 6px; align-items: center; }}
  button {{
    background: #1E293B; color: #E2E8F0; border: 1px solid #334155; border-radius: 6px;
    padding: 4px 10px; cursor: pointer; font-size: 12px;
  }}
  button:hover {{ border-color: #14B8A6; color: #2DD4BF; }}
  #canvas-wrap {{ position: relative; width: 100%; height: {height_px - 40}px; overflow: hidden; cursor: grab; }}
  #canvas-wrap:active {{ cursor: grabbing; }}
  svg {{ width: 100%; height: 100%; display: block; }}
  #tooltip {{
    position: fixed; display: none; pointer-events: none; z-index: 99;
    background: #0F172A; border: 1px solid #14B8A6; border-radius: 6px;
    padding: 6px 10px; font-size: 12px; color: #F8FAFC; box-shadow: 0 4px 12px rgba(0,0,0,0.5);
  }}
  #info-bar {{
    position: fixed; bottom: 10px; left: 12px; background: rgba(15,23,42,0.92);
    border: 1px solid #334155; border-radius: 6px; padding: 6px 12px; font-size: 12px; color: #CBD5E1;
  }}
</style>
</head>
<body>
<div class="toolbar">
  <div class="toolbar-group">
    <button onclick="zoomBy(1.2)">Zoom In (+)</button>
    <button onclick="zoomBy(0.83)">Zoom Out (-)</button>
    <button onclick="resetView()">Fit to Screen</button>
    <span style="color:#64748B;margin-left:8px;">Click: Select | Shift+Click: Multi-select | Drag: Pan | Wheel: Zoom</span>
  </div>
  <div class="toolbar-group">
    <span id="sel-count" style="color:#2DD4BF;">0 selected</span>
  </div>
</div>
<div id="canvas-wrap">
  <svg id="pid-svg" viewBox="0 0 {w} {h}">
    <defs>
      <pattern id="grid" width="40" height="40" patternUnits="userSpaceOnUse">
        <path d="M 40 0 L 0 0 0 40" fill="none" stroke="#1E293B" stroke-width="0.8"/>
      </pattern>
    </defs>
    <g id="viewport">
      <rect x="0" y="0" width="{w}" height="{h}" fill="url(#grid)" />
      {bg_tag}
      <g id="edges-layer"></g>
      <g id="nodes-layer"></g>
    </g>
  </svg>
</div>
<div id="tooltip"></div>
<div id="info-bar">Hover or click any P&ID component to inspect connections.</div>

<script>
const nodes = {nodes_json};
const edges = {edges_json};
const svg = document.getElementById("pid-svg");
const vp = document.getElementById("viewport");
const edgesLayer = document.getElementById("edges-layer");
const nodesLayer = document.getElementById("nodes-layer");
const tooltip = document.getElementById("tooltip");
const infoBar = document.getElementById("info-bar");
const selCount = document.getElementById("sel-count");

let scale = 1, tx = 0, ty = 0, dragging = false, sx = 0, sy = 0;
const selected = new Set();

function applyTransform() {{
  vp.setAttribute("transform", `translate(${{tx}}, ${{ty}}) scale(${{scale}})`);
}}
function zoomBy(f) {{
  scale = Math.max(0.4, Math.min(5.0, scale * f));
  applyTransform();
}}
function resetView() {{
  scale = 1; tx = 0; ty = 0; applyTransform();
}}

const wrap = document.getElementById("canvas-wrap");
wrap.addEventListener("mousedown", e => {{
  if (e.target.closest(".pid-node")) return;
  dragging = true; sx = e.clientX - tx; sy = e.clientY - ty;
}});
window.addEventListener("mousemove", e => {{
  if (!dragging) return;
  tx = e.clientX - sx; ty = e.clientY - sy; applyTransform();
}});
window.addEventListener("mouseup", () => {{ dragging = false; }});
wrap.addEventListener("wheel", e => {{
  e.preventDefault();
  zoomBy(e.deltaY < 0 ? 1.1 : 0.9);
}}, {{ passive: false }});

function render() {{
  edgesLayer.innerHTML = "";
  nodesLayer.innerHTML = "";

  const connectedIds = new Set();
  edges.forEach(e => {{
    const isConn = selected.has(e.source) || selected.has(e.target);
    if (isConn) {{ connectedIds.add(e.source); connectedIds.add(e.target); }}
    const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
    line.setAttribute("x1", e.x1); line.setAttribute("y1", e.y1);
    line.setAttribute("x2", e.x2); line.setAttribute("y2", e.y2);
    line.setAttribute("stroke", isConn ? "#2DD4BF" : "#475569");
    line.setAttribute("stroke-width", isConn ? "3" : "1.4");
    if (e.type === "measures" || e.type === "controls" || e.type === "signal_to") {{
      line.setAttribute("stroke-dasharray", "5,4");
    }}
    edgesLayer.appendChild(line);
  }});

  nodes.forEach(n => {{
    const g = document.createElementNS("http://www.w3.org/2000/svg", "g");
    g.setAttribute("class", "pid-node");
    g.style.cursor = "pointer";
    const isSel = selected.has(n.id);
    const isRel = connectedIds.has(n.id);
    const stroke = isSel ? "#FFFFFF" : (n.highlight ? "#FACC15" : (isRel ? "#2DD4BF" : n.color));
    const sw = isSel || n.highlight ? "3" : "1.8";

    let shape;
    if (n.type === "Instrument") {{
      shape = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      shape.setAttribute("cx", n.cx); shape.setAttribute("cy", n.cy);
      shape.setAttribute("r", 14);
    }} else {{
      shape = document.createElementNS("http://www.w3.org/2000/svg", "rect");
      shape.setAttribute("x", n.cx - n.bw / 2); shape.setAttribute("y", n.cy - n.bh / 2);
      shape.setAttribute("width", n.bw); shape.setAttribute("height", n.bh);
      shape.setAttribute("rx", 4);
    }}
    shape.setAttribute("fill", isSel ? "rgba(20,184,166,0.35)" : "rgba(15,23,42,0.75)");
    shape.setAttribute("stroke", stroke);
    shape.setAttribute("stroke-width", sw);
    g.appendChild(shape);

    const txt = document.createElementNS("http://www.w3.org/2000/svg", "text");
    txt.setAttribute("x", n.cx); txt.setAttribute("y", n.cy + (n.type === "Instrument" ? 24 : n.bh / 2 + 12));
    txt.setAttribute("text-anchor", "middle");
    txt.setAttribute("fill", isSel ? "#2DD4BF" : "#E2E8F0");
    txt.setAttribute("font-size", "10");
    txt.setAttribute("font-weight", isSel ? "700" : "500");
    txt.textContent = n.label;
    g.appendChild(txt);

    g.addEventListener("mouseenter", ev => {{
      tooltip.style.display = "block";
      tooltip.innerHTML = `<strong>${{n.label}}</strong><br/>Type: ${{n.type}}${{n.kind ? " (" + n.kind + ")" : ""}}<br/>Confidence: ${{n.confidence}}`;
    }});
    g.addEventListener("mousemove", ev => {{
      tooltip.style.left = (ev.clientX + 12) + "px";
      tooltip.style.top = (ev.clientY + 12) + "px";
    }});
    g.addEventListener("mouseleave", () => {{ tooltip.style.display = "none"; }});

    g.addEventListener("click", ev => {{
      ev.stopPropagation();
      if (!ev.shiftKey) selected.clear();
      if (selected.has(n.id)) selected.delete(n.id); else selected.add(n.id);
      selCount.textContent = `${{selected.size}} selected`;
      infoBar.innerHTML = `Selected: <strong>${{n.label}}</strong> (${{n.type}}${{n.kind ? " - " + n.kind : ""}}) | Connected edges highlighted in teal`;
      render();
    }});

    g.addEventListener("dblclick", ev => {{
      ev.stopPropagation();
      infoBar.innerHTML = `<strong>[Detail] ${{n.label}}</strong> | ID: ${{n.id}} | Type: ${{n.type}} | Confidence: ${{n.confidence}}`;
    }});

    nodesLayer.appendChild(g);
  }});
}}

render();
</script>
</body>
</html>
"""
