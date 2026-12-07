"""Generalisation tests across unseen PDF layouts, types, and naming conventions."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "skills" / "pid-to-kg" / "scripts"))

from emerson_pid.extractor import auto_extract_workspace  # noqa: E402
from emerson_pid.graph_viz import build_interactive_graph_html  # noqa: E402
from emerson_pid.workspace import run_script  # noqa: E402
from pidkg.build import build_graph, load_extractions  # noqa: E402
from pidkg.isa import parse_isa_tag  # noqa: E402


def _make_vector_pid_pdf(path: Path) -> None:
    """Create a synthetic unseen vector_text P&ID PDF using matplotlib."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Circle, Rectangle

    fig, ax = plt.subplots(figsize=(11, 7))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    # Equipment boxes + labels
    ax.add_patch(Rectangle((0.10, 0.40), 0.12, 0.22, fill=False, lw=2))
    ax.text(0.16, 0.51, "V-301", ha="center", va="center", fontsize=11, fontweight="bold")

    ax.add_patch(Circle((0.42, 0.48), 0.04, fill=False, lw=2))
    ax.text(0.42, 0.48, "P-301", ha="center", va="center", fontsize=10, fontweight="bold")

    ax.add_patch(Rectangle((0.68, 0.42), 0.14, 0.14, fill=False, lw=2))
    ax.text(0.75, 0.49, "HX-301", ha="center", va="center", fontsize=11, fontweight="bold")

    # Connecting pipe lines (continuous dark ink)
    ax.plot([0.22, 0.38], [0.48, 0.48], color="black", lw=2.5)
    ax.plot([0.46, 0.68], [0.48, 0.48], color="black", lw=2.5)

    # Instruments & control valve
    ax.add_patch(Circle((0.55, 0.62), 0.03, fill=False, lw=1.5))
    ax.text(0.55, 0.62, "FT-301", ha="center", va="center", fontsize=8)
    ax.plot([0.55, 0.55], [0.48, 0.59], color="black", lw=1.2)

    ax.add_patch(Circle((0.55, 0.78), 0.03, fill=False, lw=1.5))
    ax.text(0.55, 0.78, "FIC-301", ha="center", va="center", fontsize=8)

    ax.text(0.62, 0.52, "FV-301", ha="center", va="center", fontsize=8)

    # Title block
    ax.text(0.85, 0.12, "PID-301", ha="center", va="center", fontsize=12, fontweight="bold")
    # Extra text to exceed MIN_TEXT_CHARS=50
    ax.text(0.50, 0.06, "SYNTHETIC PROCESS UNIT 300 FEED AND HEAT EXCHANGER P&ID", ha="center", fontsize=9)

    fig.savefig(path, format="pdf", bbox_inches="tight")
    plt.close(fig)


def _make_raster_pid_pdf(path: Path) -> None:
    """Create a synthetic scanned raster-only PDF."""
    img = Image.new("RGB", (1600, 1000), "white")
    d = ImageDraw.Draw(img)
    d.rectangle([180, 350, 380, 650], outline="black", width=5)
    d.line([380, 500, 900, 500], fill="black", width=5)
    d.ellipse([900, 440, 1020, 560], outline="black", width=5)
    img.save(path, "PDF", resolution=150.0)


def test_comma_separated_isa_tags_parse_properly():
    t = parse_isa_tag("LIT-600,201A")
    assert t is not None
    assert t.variable == "level"
    assert t.role == "transmitter"
    assert t.loop_key == "L-600,201"


def test_unseen_vector_pid_pipeline_and_interactive_viz(tmp_path):
    pdf_path = tmp_path / "unseen_unit300.pdf"
    _make_vector_pid_pdf(pdf_path)

    ws = tmp_path / "work" / "unit300"
    rc1, out1 = run_script("probe_pdf.py", [str(pdf_path), "--work", str(ws), "--plant-name", "Unit 300"])
    assert rc1 == 0, out1

    rc2, out2 = run_script("render_pages.py", [str(ws)])
    assert rc2 == 0, out2

    rc3, out3 = run_script("make_hints.py", [str(ws)])
    assert rc3 == 0, out3

    extracted = auto_extract_workspace(ws)
    assert len(extracted) == 1

    pages = load_extractions(ws / "extract")
    kg = build_graph(pages, "unit300", "Unit 300", "unseen_unit300.pdf")

    node_labels = {n.label for n in kg.nodes}
    assert {"V-301", "P-301", "HX-301", "FT-301", "FIC-301", "FV-301"} <= node_labels

    # Graphical ink continuity should produce FLOWS_TO / FEEDS and ControlLoop F-301
    edge_types = {e.type for e in kg.edges}
    assert "FLOWS_TO" in edge_types
    assert "FEEDS" in edge_types
    assert any(n.type == "ControlLoop" and "F-301" in n.label for n in kg.nodes)

    html = build_interactive_graph_html(kg)
    assert "V-301" in html
    assert "FEEDS" in html
    assert "kgCanvas" in html

    html_with_pipes = build_interactive_graph_html(kg, include_types=("Equipment", "PipeSegment"))
    assert "FLOWS_TO" in html_with_pipes


def test_unseen_raster_pdf_is_not_rejected(tmp_path):
    pdf_path = tmp_path / "scanned_sheet.pdf"
    _make_raster_pid_pdf(pdf_path)

    ws = tmp_path / "work" / "scanned"
    rc1, out1 = run_script("probe_pdf.py", [str(pdf_path), "--work", str(ws), "--plant-name", "Scanned Plant"])
    assert rc1 == 0, out1
    manifest = json.loads((ws / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["pages"][0]["page_class"] == "raster"

    rc2, _ = run_script("render_pages.py", [str(ws)])
    assert rc2 == 0
    rc3, _ = run_script("make_hints.py", [str(ws)])
    assert rc3 == 0

    extracted = auto_extract_workspace(ws)
    assert len(extracted) == 1
    kg = build_graph(load_extractions(ws / "extract"), "scanned", "Scanned Plant", "scanned_sheet.pdf")
    assert any(n.type == "Sheet" for n in kg.nodes)
