"""Convert P&ID PDF / Knowledge Graph into an AutoCAD-compatible DXF file."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import ezdxf
from ezdxf.enums import TextEntityAlignment


LAYER_COLORS = {
    "EQUIPMENT": 5,       # Blue
    "INSTRUMENTS": 3,     # Green
    "VALVES": 2,          # Yellow
    "PIPING": 7,          # White/Black
    "SIGNALS": 6,         # Magenta
    "OFFPAGE": 4,         # Cyan
    "TEXT": 7,            # White/Black
    "BORDER": 8,          # Gray
}


def _node_xy(node: Any, page_no: int, width: float = 1000.0, height: float = 700.0) -> tuple[float, float]:
    """Return DXF (x, y) coordinates for a node on a given page."""
    for p in getattr(node, "provenance", []) or []:
        if getattr(p, "page", None) == page_no and getattr(p, "bbox", None):
            x0, y0, x1, y1 = p.bbox
            cx = ((x0 + x1) / 2.0) * width
            # Flip Y for CAD coordinate system (origin bottom-left)
            cy = (1.0 - ((y0 + y1) / 2.0)) * height
            return cx, cy
    # Fallback deterministic layout based on hash if no bbox
    h = abs(hash(node.id))
    return 100.0 + (h % 800), 100.0 + ((h // 800) % 500)


def export_kg_to_dxf_bytes(kg: Any, page_no: int = 1) -> bytes:
    """Export a KnowledgeGraph (or single page of it) to DXF bytes."""
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()

    for layer_name, color in LAYER_COLORS.items():
        if layer_name not in doc.layers:
            doc.layers.add(layer_name, color=color)

    width, height = 1000.0, 700.0

    # Drawing border & title block
    msp.add_lwpolyline(
        [(0, 0), (width, 0), (width, height), (0, height), (0, 0)],
        dxfattribs={"layer": "BORDER"},
    )
    plant_name = getattr(getattr(kg, "plant", None), "name", "P&ID Plant")
    msp.add_text(
        f"{plant_name} - Sheet {page_no}",
        dxfattribs={"layer": "TEXT", "height": 14},
    ).set_placement((20, height - 30), align=TextEntityAlignment.LEFT)

    # Filter nodes for this page (or all non-Plant/Sheet nodes if single-page)
    nodes_by_id: dict[str, tuple[Any, float, float]] = {}
    for n in kg.nodes:
        if n.type in ("Plant", "Sheet", "PipeSegment"):
            continue
        cx, cy = _node_xy(n, page_no, width, height)
        nodes_by_id[n.id] = (n, cx, cy)

        if n.type == "Equipment":
            # Rectangle symbol
            w_box, h_box = 44.0, 28.0
            msp.add_lwpolyline(
                [
                    (cx - w_box / 2, cy - h_box / 2),
                    (cx + w_box / 2, cy - h_box / 2),
                    (cx + w_box / 2, cy + h_box / 2),
                    (cx - w_box / 2, cy + h_box / 2),
                    (cx - w_box / 2, cy - h_box / 2),
                ],
                dxfattribs={"layer": "EQUIPMENT"},
            )
            msp.add_text(
                n.label,
                dxfattribs={"layer": "TEXT", "height": 8},
            ).set_placement((cx, cy + h_box / 2 + 6), align=TextEntityAlignment.CENTER)
        elif n.type == "Instrument":
            # ISA bubble (circle)
            msp.add_circle((cx, cy), radius=12.0, dxfattribs={"layer": "INSTRUMENTS"})
            msp.add_text(
                n.label,
                dxfattribs={"layer": "TEXT", "height": 7},
            ).set_placement((cx, cy), align=TextEntityAlignment.MIDDLE_CENTER)
        elif n.type == "Component":
            # Valve / fitting bowtie
            msp.add_lwpolyline(
                [
                    (cx - 10, cy - 7),
                    (cx + 10, cy + 7),
                    (cx + 10, cy - 7),
                    (cx - 10, cy + 7),
                    (cx - 10, cy - 7),
                ],
                dxfattribs={"layer": "VALVES"},
            )
            msp.add_text(
                n.label,
                dxfattribs={"layer": "TEXT", "height": 7},
            ).set_placement((cx, cy + 12), align=TextEntityAlignment.CENTER)
        else:
            msp.add_circle((cx, cy), radius=8.0, dxfattribs={"layer": "OFFPAGE"})
            msp.add_text(
                n.label,
                dxfattribs={"layer": "TEXT", "height": 7},
            ).set_placement((cx, cy + 12), align=TextEntityAlignment.CENTER)

    # Draw edges
    for e in kg.edges:
        if e.source in nodes_by_id and e.target in nodes_by_id:
            _, x1, y1 = nodes_by_id[e.source]
            _, x2, y2 = nodes_by_id[e.target]
            layer = "SIGNALS" if e.type in ("measures", "controls", "signal_to") else "PIPING"
            msp.add_line((x1, y1), (x2, y2), dxfattribs={"layer": layer})

    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode("utf-8")


def export_kg_to_dxf_file(kg: Any, out_path: Path, page_no: int = 1) -> Path:
    """Write DXF to disk and return the path."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(export_kg_to_dxf_bytes(kg, page_no=page_no))
    return out_path
