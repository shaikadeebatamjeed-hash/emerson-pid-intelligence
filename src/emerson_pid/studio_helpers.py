"""Helpers for P&ID Studio editing, nearest-neighbor analysis, and GraphML/JSON export."""

from __future__ import annotations

import io
import json
import math
from collections import deque
from pathlib import Path
from typing import Any

import networkx as nx
from PIL import Image, ImageDraw


def export_kg_to_graphml_bytes(kg: Any) -> bytes:
    """Convert a KnowledgeGraph to GraphML bytes."""
    g = nx.DiGraph()
    for n in kg.nodes:
        g.add_node(
            n.id,
            label=str(n.label),
            type=str(n.type),
            kind=str(n.kind or ""),
            confidence=float(n.confidence),
            sheets=",".join(n.sheets or []),
        )
    for e in kg.edges:
        g.add_edge(
            e.source,
            e.target,
            type=str(e.type),
            confidence=float(getattr(e, "confidence", 1.0)),
        )
    buf = io.BytesIO()
    nx.write_graphml(g, buf)
    return buf.getvalue()


def _node_center(node: Any, page_no: int | None = None) -> tuple[float, float] | None:
    for p in getattr(node, "provenance", []) or []:
        if page_no is not None and getattr(p, "page", None) != page_no:
            continue
        bbox = getattr(p, "bbox", None)
        if bbox and len(bbox) == 4:
            return ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)
    return None


def find_nearest_instruments_and_valves(
    graph: Any,
    equipment_id: str,
    max_results: int = 10,
) -> list[dict[str, Any]]:
    """Find nearest Instruments and Valves (Components) to an Equipment node.

    Combines graph-hop distance (BFS) with spatial Euclidean distance when bboxes exist.
    """
    if equipment_id not in graph.nodes:
        return []

    eq_node = graph.nodes[equipment_id]
    eq_center = _node_center(eq_node)

    # Build undirected adjacency for hop distance
    adj: dict[str, list[tuple[str, str]]] = {}
    for e in graph.kg.edges:
        adj.setdefault(e.source, []).append((e.target, e.type))
        adj.setdefault(e.target, []).append((e.source, e.type))

    dist_hops: dict[str, tuple[int, str]] = {equipment_id: (0, "self")}
    q: deque[str] = deque([equipment_id])
    while q:
        curr = q.popleft()
        d, _ = dist_hops[curr]
        for nxt, etype in adj.get(curr, []):
            if nxt not in dist_hops:
                dist_hops[nxt] = (d + 1, etype)
                q.append(nxt)

    results: list[dict[str, Any]] = []
    for nid, n in graph.nodes.items():
        if nid == equipment_id or n.type not in ("Instrument", "Component"):
            continue
        hops, rel_type = dist_hops.get(nid, (999, "unconnected"))
        spatial_dist: float | None = None
        nc = _node_center(n)
        if eq_center and nc:
            spatial_dist = round(math.hypot(eq_center[0] - nc[0], eq_center[1] - nc[1]), 4)

        results.append(
            {
                "Tag": n.label,
                "Type": n.type,
                "Kind": n.kind or "-",
                "Graph Hops": hops if hops < 999 else None,
                "Relation": rel_type,
                "Spatial Dist": spatial_dist,
                "Node ID": nid,
            }
        )

    results.sort(
        key=lambda r: (
            r["Graph Hops"] if r["Graph Hops"] is not None else 999,
            r["Spatial Dist"] if r["Spatial Dist"] is not None else 999.0,
            r["Tag"],
        )
    )
    return results[:max_results]


def render_studio_canvas(
    kg: Any,
    page_no: int = 1,
    width: int = 1100,
    height: int = 700,
    show_grid: bool = True,
) -> Image.Image:
    """Render an interactive-style 2D P&ID Studio canvas with symbols, grid, and piping."""
    img = Image.new("RGB", (width, height), (248, 250, 252))
    draw = ImageDraw.Draw(img)

    if show_grid:
        for x in range(0, width, 50):
            draw.line([(x, 0), (x, height)], fill=(226, 232, 240), width=1)
        for y in range(0, height, 50):
            draw.line([(0, y), (width, y)], fill=(226, 232, 240), width=1)

    # Border
    draw.rectangle([4, 4, width - 5, height - 5], outline=(100, 116, 139), width=2)

    coords: dict[str, tuple[int, int]] = {}
    for n in kg.nodes:
        if n.type in ("Plant", "Sheet", "PipeSegment"):
            continue
        c = _node_center(n, page_no=page_no) or _node_center(n)
        if c:
            px = int(max(30, min(width - 30, c[0] * width)))
            py = int(max(30, min(height - 30, c[1] * height)))
        else:
            h = abs(hash(n.id))
            px = 80 + (h % (width - 160))
            py = 80 + ((h // 800) % (height - 160))
        coords[n.id] = (px, py)

    # Draw edges first
    for e in kg.edges:
        if e.source in coords and e.target in coords:
            x1, y1 = coords[e.source]
            x2, y2 = coords[e.target]
            is_sig = e.type in ("measures", "controls", "signal_to")
            color = (16, 185, 129) if is_sig else (51, 65, 85)
            draw.line([(x1, y1), (x2, y2)], fill=color, width=2 if not is_sig else 1)

    # Draw nodes
    for n in kg.nodes:
        if n.id not in coords:
            continue
        cx, cy = coords[n.id]
        if n.type == "Equipment":
            draw.rectangle([cx - 26, cy - 16, cx + 26, cy + 16], fill=(219, 234, 254), outline=(22, 119, 255), width=2)
        elif n.type == "Instrument":
            draw.ellipse([cx - 14, cy - 14, cx + 14, cy + 14], fill=(209, 250, 229), outline=(16, 185, 129), width=2)
        elif n.type == "Component":
            draw.polygon([(cx - 12, cy - 8), (cx + 12, cy + 8), (cx + 12, cy - 8), (cx - 12, cy + 8)], fill=(254, 243, 199), outline=(245, 158, 11))
        else:
            draw.ellipse([cx - 10, cy - 10, cx + 10, cy + 10], fill=(243, 232, 255), outline=(168, 85, 247), width=2)
        draw.text((cx - 20, cy + 18), n.label, fill=(15, 23, 42))

    return img


def save_studio_graph(kg_dir: Path, kg: Any) -> None:
    """Persist edited KnowledgeGraph back to graph.json."""
    graph_path = kg_dir / "graph.json"
    graph_path.write_text(
        json.dumps(kg.model_dump(mode="json"), indent=2),
        encoding="utf-8",
    )
