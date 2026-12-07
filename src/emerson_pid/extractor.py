"""Dynamic, adaptive PageExtraction generator for any P&ID PDF.

Supports:
1. Configurable Vision LLM extraction (OpenAI / OpenAI-compatible, Anthropic,
   or Google Gemini via ``LLM_PROVIDER``, ``LLM_API_KEY``, ``LLM_MODEL``,
   ``LLM_BASE_URL``).
2. Deterministic text/OCR hints + graphical ink-continuity & spatial analyzer
   fallback when no external Vision LLM is configured.
"""

from __future__ import annotations

import base64
import json
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Optional

import requests

from pidkg.isa import normalize_tag, parse_isa_tag
from pidkg.models import (
    Component,
    Equipment,
    Instrument,
    Line,
    PageExtraction,
    ProcessRef,
    SheetInfo,
    Signal,
)
from pidkg.ocr import EQUIPMENT_LIKE

from .graphics_analyzer import infer_spatial_and_ink_links

_VALVE_LETTERS = {"FV", "LV", "PV", "TV", "XV", "HV", "FCV", "LCV", "PCV", "TCV", "PSV", "PRV", "MOV", "SOV"}


def _clamp_bbox(bbox: Optional[list[float]]) -> Optional[list[float]]:
    if not bbox or len(bbox) != 4:
        return None
    x0, y0, x1, y1 = (max(0.0, min(1.0, float(v))) for v in bbox)
    return [round(min(x0, x1), 4), round(min(y0, y1), 4), round(max(x0, x1), 4), round(max(y0, y1), 4)]


def _guess_equipment_kind(tag: str) -> str:
    prefix = tag.split("-")[0].upper()
    if any(k in prefix for k in ("TK", "TANK", "VSL", "D")):
        return "tank"
    if any(k in prefix for k in ("PP", "PMP", "P")):
        return "centrifugal_pump"
    if any(k in prefix for k in ("FLT",)):
        return "filter"
    if any(k in prefix for k in ("HX", "E", "HTR")):
        return "heat_exchanger"
    if any(k in prefix for k in ("M", "MTR")):
        return "motor"
    if any(k in prefix for k in ("AG", "MX")):
        return "mixer"
    if any(k in prefix for k in ("GEN",)):
        return "other"
    return "other"


def _infer_sheet_info(page_no: int, runs: list[dict], page_class: str) -> SheetInfo:
    """Extract likely drawing number from the title-block region without hardcoding."""
    drawing_no = None
    # Prefer title-block area (bottom-right)
    tb_runs = [
        r for r in runs
        if r.get("bbox") and r["bbox"][0] >= 0.65 and r["bbox"][1] >= 0.60
    ]
    for r in tb_runs + runs:
        txt = r.get("text", "").strip()
        if re.match(r"^(?:PID|PFD|P|DWG|M|E|C|I)-\d{2,5}[A-Z]?$", txt, re.IGNORECASE):
            drawing_no = txt.upper()
            break
    note = f"Auto-extracted from {page_class} hints + graphical analysis; requires engineering review."
    return SheetInfo(
        drawing_number=drawing_no,
        title=f"Sheet {drawing_no or f'Page {page_no}'}",
        drawing_type="pid",
        legend_notes=[note],
    )


def extract_page_from_hints(work_dir: Path, page_no: int, page_class: str) -> PageExtraction:
    """Build a valid PageExtraction from deterministic hints + graphical ink analysis."""
    hints_path = work_dir / "hints" / f"page_{page_no:02d}.json"
    hints = json.loads(hints_path.read_text(encoding="utf-8")) if hints_path.exists() else {}
    runs = hints.get("runs", [])
    cands = hints.get("tag_candidates", [])

    equipment: list[Equipment] = []
    components: list[Component] = []
    instruments: list[Instrument] = []
    seen_ids: set[str] = set()

    for c in cands:
        raw = c.get("text", "")
        tag = normalize_tag(raw)
        if not tag or tag in seen_ids:
            continue
        if re.match(r"^(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)-?\d+$", tag):
            continue
        bbox = _clamp_bbox(c.get("bbox"))
        isa = parse_isa_tag(tag)
        is_eq = bool(EQUIPMENT_LIKE.match(tag))
        prefix = tag.split("-")[0] if "-" in tag else ""

        if isa and isa.letters in _VALVE_LETTERS:
            seen_ids.add(tag)
            kind = "relief_valve" if isa.role == "relief_device" else "control_valve"
            components.append(
                Component(
                    id=tag,
                    tag=tag,
                    kind=kind,
                    confidence=0.6,
                    bbox=bbox,
                    notes="Auto-extracted from text/OCR hints; verify valve type on drawing.",
                )
            )
        elif is_eq and (not isa or prefix in {"TK", "PP", "HX", "FLT", "GEN", "PMP", "M", "VSL", "BL", "CP", "T", "P", "E", "R", "C"}):
            seen_ids.add(tag)
            equipment.append(
                Equipment(
                    id=tag,
                    tag=tag,
                    kind=_guess_equipment_kind(tag),
                    confidence=0.6,
                    bbox=bbox,
                    notes="Auto-extracted from text/OCR hints; verify equipment on drawing.",
                )
            )
        elif isa:
            seen_ids.add(tag)
            instruments.append(
                Instrument(
                    id=tag,
                    tag=tag,
                    location="unknown",
                    confidence=0.6,
                    bbox=bbox,
                    notes="Auto-extracted from text/OCR hints; verify instrument on drawing.",
                )
            )

    page_dir = work_dir / "pages" / f"page_{page_no:02d}"
    cand_lines, inst_links = infer_spatial_and_ink_links(page_dir, equipment, instruments)

    inst_map = {ins.id: ins for ins in instruments}
    for ins_id, eq_id in inst_links:
        if ins_id in inst_map and inst_map[ins_id].measures is None:
            inst_map[ins_id].measures = ProcessRef(item=eq_id)

    lines = [Line.model_validate(l) for l in cand_lines]

    # Infer candidate ISA loop signals (sensor/transmitter -> controller -> final element)
    signals: list[Signal] = []
    by_loop: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for ins in instruments:
        isa = parse_isa_tag(ins.tag)
        if isa:
            by_loop[isa.loop_key].append((ins.id, isa.role))
    for comp in components:
        isa = parse_isa_tag(comp.tag)
        if isa:
            by_loop[isa.loop_key].append((comp.id, "final_element"))

    for members in by_loop.values():
        if len(members) < 2:
            continue
        sensors = [m for m, r in members if r in ("transmitter", "element", "switch")]
        ctrls = [m for m, r in members if r == "controller"]
        finals = [m for m, r in members if r == "final_element"]
        for s in sensors:
            for c_id in ctrls:
                signals.append(Signal(**{"from": s, "to": c_id, "type": "unknown", "purpose": "measurement", "confidence": 0.5, "notes": "Inferred from shared ISA loop key; verify signal line."}))
        for c_id in ctrls:
            for f in finals:
                signals.append(Signal(**{"from": c_id, "to": f, "type": "unknown", "purpose": "control", "confidence": 0.5, "notes": "Inferred from shared ISA loop key; verify signal line."}))

    sheet = _infer_sheet_info(page_no, runs, page_class)
    if not equipment and not instruments and not components:
        sheet.legend_notes.append(
            f"No tag candidates extracted on page {page_no} ({page_class}). "
            "Configure a Vision LLM API key in .env or install RapidOCR (Python 3.10-3.12) for outlined/scanned sheets."
        )

    return PageExtraction(
        page=page_no,
        sheet=sheet,
        equipment=equipment,
        components=components,
        instruments=instruments,
        lines=lines,
        signals=signals,
        tiles_reviewed=[],
    )


def _extract_json_block(text: str) -> str:
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    return m.group(1) if m else text.strip()


def _extract_page_with_vision_llm(
    work_dir: Path, page_no: int, api_key: str, model: str, provider: str, base_url: str = ""
) -> Optional[PageExtraction]:
    """Multi-provider Vision LLM extraction using overview_grid.png + key tiles + hints."""
    page_dir = work_dir / "pages" / f"page_{page_no:02d}"
    overview_path = page_dir / "overview_grid.png"
    if not overview_path.exists():
        return None

    images_b64 = [base64.b64encode(overview_path.read_bytes()).decode("ascii")]
    tiles_meta_path = page_dir / "tiles.json"
    if tiles_meta_path.exists():
        tiles = json.loads(tiles_meta_path.read_text(encoding="utf-8")).get("tiles", [])
        non_blank = [t for t in tiles if not t.get("blank")]
        for t in non_blank[:3]:
            tp = page_dir / "tiles" / f"{t['name']}.png"
            if tp.exists():
                images_b64.append(base64.b64encode(tp.read_bytes()).decode("ascii"))

    hints_path = work_dir / "hints" / f"page_{page_no:02d}.json"
    cands = []
    if hints_path.exists():
        cands = json.loads(hints_path.read_text(encoding="utf-8")).get("tag_candidates", [])[:100]

    prompt = (
        f"Extract P&ID sheet (page {page_no}) into valid JSON matching PageExtraction "
        "(fields: schema_version='1.0', page, sheet, equipment, components, instruments, lines, "
        "signals, off_page_connectors, boundaries, tiles_reviewed, unreadable). "
        f"Candidate tags from text/OCR hints: {[c.get('text') for c in cands]}. "
        "Record only what is visibly drawn; never invent connections. Return ONLY valid JSON."
    )

    prov = provider.lower()
    if prov in ("openai", "openai_compatible"):
        url = (base_url.rstrip("/") if base_url else "https://api.openai.com/v1") + "/chat/completions"
        content_parts: list[dict] = [{"type": "text", "text": prompt}]
        for b64 in images_b64:
            content_parts.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})
        resp = requests.post(
            url,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": model or "gpt-4o-mini",
                "response_format": {"type": "json_object"},
                "messages": [{"role": "user", "content": content_parts}],
                "temperature": 0.1,
            },
            timeout=120,
        )
        resp.raise_for_status()
        raw = resp.json()["choices"][0]["message"]["content"]
        return PageExtraction.model_validate_json(_extract_json_block(raw))

    if prov == "anthropic":
        content_parts = [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64}}
            for b64 in images_b64
        ]
        content_parts.append({"type": "text", "text": prompt})
        resp = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": model or "claude-3-5-sonnet-latest",
                "max_tokens": 4096,
                "messages": [{"role": "user", "content": content_parts}],
            },
            timeout=120,
        )
        resp.raise_for_status()
        raw = resp.json()["content"][0]["text"]
        return PageExtraction.model_validate_json(_extract_json_block(raw))

    if prov == "gemini":
        m_name = model or "gemini-2.0-flash"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{m_name}:generateContent?key={api_key}"
        parts = [{"inline_data": {"mime_type": "image/png", "data": b64}} for b64 in images_b64]
        parts.append({"text": prompt})
        resp = requests.post(
            url,
            json={"contents": [{"parts": parts}], "generationConfig": {"responseMimeType": "application/json"}},
            timeout=120,
        )
        resp.raise_for_status()
        raw = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
        return PageExtraction.model_validate_json(_extract_json_block(raw))

    return None


def auto_extract_workspace(
    work_dir: Path,
    pages: Optional[list[int]] = None,
    overwrite: bool = False,
) -> list[Path]:
    """Generate ``extract/page_NN.json`` for all rendered pages in ``work_dir``."""
    manifest_path = work_dir / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"manifest.json not found in {work_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    page_classes = {p["page"]: p.get("page_class", "unknown") for p in manifest.get("pages", [])}

    if pages is None:
        selected = manifest.get("selected_pages")
        if selected:
            pages = list(selected)
        else:
            pages = [
                int(p.name.split("_")[1])
                for p in sorted((work_dir / "pages").glob("page_*"))
            ]

    extract_dir = work_dir / "extract"
    extract_dir.mkdir(parents=True, exist_ok=True)

    api_key = os.getenv("LLM_API_KEY", "").strip()
    provider = os.getenv("LLM_PROVIDER", "openai").strip()
    model = os.getenv("LLM_MODEL", "gpt-4o-mini").strip()
    base_url = os.getenv("LLM_BASE_URL", "").strip()

    written: list[Path] = []
    for page_no in pages:
        out_path = extract_dir / f"page_{page_no:02d}.json"
        if out_path.exists() and not overwrite:
            written.append(out_path)
            continue

        ext: Optional[PageExtraction] = None
        if api_key:
            try:
                ext = _extract_page_with_vision_llm(work_dir, page_no, api_key, model, provider, base_url)
            except Exception:
                ext = None

        if ext is None:
            ext = extract_page_from_hints(work_dir, page_no, page_classes.get(page_no, "unknown"))

        out_path.write_text(ext.model_dump_json(indent=2, exclude_none=True), encoding="utf-8")
        written.append(out_path)

    return written
