#!/usr/bin/env python3
"""Universal Multi-CAD PDF Normalization Layer for P&ID Knowledge Graphs.

Handles all 3 CAD PDF export styles automatically:
1. TrueType Vector Text + PDF Comments/Annotations (SmartPlant, modern AutoCAD)
2. Garbled Custom Glyph Encodings (MicroStation -> auto-detected & routed to OCR/VLM)
3. SHX Stroked Vector Text & Scanned Raster PDFs -> High-DPI overlapping tiles -> OCR or VLM (Gemini / OpenAI / Ollama)

Usage:
    python pdf_normalizer.py drawing.pdf --out work/my-plant/normalized [--dpi 250] [--tiles]
"""

from __future__ import annotations

import argparse
import base64
import ctypes
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from pidkg import ocr as pid_ocr  # noqa: E402
from pidkg.pdf import probe_page, text_runs  # noqa: E402


def extract_pdf_annotations(page, width_pt: float, height_pt: float) -> list[dict[str, Any]]:
    """Extract PDF Comments / FreeText / Text annotations (common in older AutoCAD PDFs)."""
    import pypdfium2.raw as pdfium_c

    out: list[dict[str, Any]] = []
    try:
        count = pdfium_c.FPDFPage_GetAnnotCount(page.raw)
    except Exception:
        return out
    if count <= 0 or width_pt <= 0 or height_pt <= 0:
        return out

    key = ctypes.create_string_buffer(b"Contents")
    for i in range(count):
        annot = pdfium_c.FPDFPage_GetAnnot(page.raw, i)
        if not annot:
            continue
        try:
            nbytes = pdfium_c.FPDFAnnot_GetStringValue(annot, key, None, 0)
            if nbytes <= 2:
                continue
            buf = (ctypes.c_ushort * (nbytes // 2))()
            pdfium_c.FPDFAnnot_GetStringValue(annot, key, buf, nbytes)
            txt = bytes(buf).decode("utf-16-le", errors="ignore").rstrip("\x00").strip()
            if not txt:
                continue
            rect = pdfium_c.FS_RECTF()
            if pdfium_c.FPDFAnnot_GetRect(annot, ctypes.byref(rect)):
                x0 = max(0.0, min(1.0, rect.left / width_pt))
                x1 = max(0.0, min(1.0, rect.right / width_pt))
                y0 = max(0.0, min(1.0, 1.0 - rect.top / height_pt))
                y1 = max(0.0, min(1.0, 1.0 - rect.bottom / height_pt))
                bbox = [round(min(x0, x1), 4), round(min(y0, y1), 4), round(max(x0, x1), 4), round(max(y0, y1), 4)]
            else:
                bbox = [0.0, 0.0, 0.0, 0.0]
            out.append({"text": txt, "bbox": bbox, "source": "annotation"})
        finally:
            pdfium_c.FPDFPage_CloseAnnot(annot)
    return out


def is_garbled_text(runs: list[dict[str, Any]]) -> bool:
    """Detect MicroStation / custom-font garbled ASCII where text exists but is unreadable."""
    if len(runs) < 8:
        return False
    total_chars = 0
    alnum_chars = 0
    bad_chars = 0
    for r in runs:
        t = str(r.get("text") or "")
        for ch in t:
            if ch.isspace():
                continue
            total_chars += 1
            if ch == "\ufffd" or ord(ch) < 32:
                bad_chars += 1
            elif ch.isalnum() or ch in "-_./\"'°%()":
                alnum_chars += 1
    if total_chars == 0:
        return True
    if bad_chars / total_chars > 0.15:
        return True
    return (alnum_chars / total_chars) < 0.45


def slice_image_tiles(img, rows: int = 2, cols: int = 2, overlap: float = 0.12) -> list[dict[str, Any]]:
    """Slice a PIL image into overlapping tiles with normalized [x0, y0, x1, y1] bounds."""
    w, h = img.size
    tiles: list[dict[str, Any]] = []
    step_x = w / cols
    step_y = h / rows
    pad_x = step_x * overlap
    pad_y = step_y * overlap
    for r in range(rows):
        for c in range(cols):
            x0 = max(0, int(c * step_x - pad_x))
            y0 = max(0, int(r * step_y - pad_y))
            x1 = min(w, int((c + 1) * step_x + pad_x))
            y1 = min(h, int((r + 1) * step_y + pad_y))
            tiles.append({
                "name": f"r{r}_c{c}",
                "img": img.crop((x0, y0, x1, y1)),
                "norm": [x0 / w, y0 / h, x1 / w, y1 / h],
            })
    return tiles


_P_AND_ID_VLM_PROMPT = """You are a senior Process & Instrumentation Diagram (P&ID) digitization engineer.
Analyze this P&ID image and extract ONLY real engineering symbols, tags, and connections.

SYMBOL RECOGNITION RULES:
- Equipment: Vessels, Tanks, Drums, Pig Launchers/Receivers (PGR/PGL), Pumps (centrifugal/gear/metering, PMP), Heat Exchangers, Compressors, Separators (CAB/Catch Basin).
- Valves (by symbol shape & tag):
  * Bowtie symbol = gate_valve / manual_valve; Bowtie with filled dot/triangle = globe_valve / ball_valve;
  * Arrow/Z-shape with single flow direction = check_valve;
  * Bowtie with diaphragm/dome/piston actuator = control_valve (FV, PV, LV, TV, XV, HV);
  * Spring/angled relief symbol = relief_valve (PSV, PRV, TSV, ERV);
  * Tapered trapezoid = reducer.
- Instruments (ISA-5.1 circles/squares/hexagons):
  * Circle = field instrument; Circle with horizontal line = DCS/main_panel;
  * Read multi-line bubbles together (e.g. "PT" over "011" -> "PT-011", "ZIS" over "012" -> "ZIS-012").
- Off-Page Connectors: Flag/arrow boxes at drawing edges ("FROM ...", "TO ...", e.g. OPC-1).
- Lines & Signals:
  * Solid thick/medium lines = process pipe ("lines": from -> to, with line_number if labeled e.g. 18"-P-001-X52);
  * Dashed/dotted lines = instrument signals ("signals": from -> to, type: electrical|pneumatic|software).
- IGNORE: Title blocks, General/Specific Notes, Hold Lists, Revision tables, material spec codes (BA1061, GA2081, CH1061, ASME), and nozzle numbers (N1..N13)."""


def _parse_vlm_json(raw_text: str | None) -> dict[str, Any] | None:
    """Parse JSON from VLM output, recovering from markdown fences or trailing text."""
    if not raw_text:
        return None
    txt = raw_text.strip()
    for candidate in (txt, re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.IGNORECASE | re.DOTALL).strip()):
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    start, end = txt.find("{"), txt.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(txt[start:end + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    print(f"[pdf_normalizer] VLM returned non-JSON response ({len(txt)} chars): {txt[:160]!r}", file=sys.stderr)
    return None


def _post_json_with_retry(req_factory, timeout: int = 90, label: str = "VLM") -> dict[str, Any] | None:
    """Execute a urllib JSON POST with exponential backoff on 429/5xx/timeouts."""
    max_attempts = 5
    for attempt in range(max_attempts):
        try:
            req = req_factory()
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            retryable = exc.code in (429, 500, 502, 503, 504)
            if retryable and attempt < max_attempts - 1:
                ra = exc.headers.get("Retry-After") if exc.headers else None
                delay = float(ra) if (ra and ra.isdigit()) else min(20.0, 1.5 * (2 ** attempt))
                print(f"[pdf_normalizer] {label} HTTP {exc.code}; retrying in {delay:.1f}s (attempt {attempt + 1}/{max_attempts})", file=sys.stderr)
                time.sleep(delay)
                continue
            print(f"[pdf_normalizer] {label} HTTP {exc.code}: {exc.reason}", file=sys.stderr)
            return None
        except (TimeoutError, urllib.error.URLError) as exc:
            if attempt < max_attempts - 1:
                delay = min(15.0, 1.5 * (2 ** attempt))
                print(f"[pdf_normalizer] {label} network/timeout error ({exc}); retrying in {delay:.1f}s", file=sys.stderr)
                time.sleep(delay)
                continue
            print(f"[pdf_normalizer] {label} failed after {max_attempts} attempts: {exc}", file=sys.stderr)
            return None
        except Exception as exc:
            print(f"[pdf_normalizer] {label} unexpected error: {exc}", file=sys.stderr)
            return None
    return None


def _call_vlm_json(img, prompt: str) -> dict[str, Any] | None:
    """Call Gemini, OpenAI, or Ollama Vision with retry/backoff and return parsed JSON."""
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
    ollama_vlm = (os.environ.get("OLLAMA_VISION_MODEL") or os.environ.get("OLLAMA_MODEL") or "").strip()
    if not gemini_key and not openai_key and not ollama_vlm:
        return None

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    raw_text = None
    if gemini_key:
        primary_model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip()
        models_to_try = [primary_model]
        if primary_model != "gemini-2.0-flash":
            models_to_try.append("gemini-2.0-flash")
        payload = json.dumps({
            "contents": [{"role": "user", "parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": "image/png", "data": b64}},
            ]}],
            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 8192, "response_mime_type": "application/json"},
        }).encode("utf-8")
        for model in models_to_try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            data = _post_json_with_retry(
                lambda u=url: urllib.request.Request(
                    u,
                    data=payload,
                    headers={"Content-Type": "application/json", "x-goog-api-key": gemini_key},
                    method="POST",
                ),
                timeout=90,
                label=f"Gemini({model})",
            )
            if data:
                try:
                    raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
                    break
                except Exception as exc:
                    print(f"[pdf_normalizer] Gemini({model}) response missing text: {exc}", file=sys.stderr)
    elif openai_key:
        base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini").strip()
        payload = json.dumps({
            "model": model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
            ]}],
        }).encode("utf-8")
        data = _post_json_with_retry(
            lambda: urllib.request.Request(
                f"{base_url}/chat/completions",
                data=payload,
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {openai_key}"},
                method="POST",
            ),
            timeout=90,
            label=f"OpenAI({model})",
        )
        if data:
            try:
                raw_text = data["choices"][0]["message"]["content"]
            except Exception as exc:
                print(f"[pdf_normalizer] OpenAI response missing text: {exc}", file=sys.stderr)
    elif ollama_vlm:
        ollama_url = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
        payload = json.dumps({
            "model": ollama_vlm,
            "stream": False,
            "format": "json",
            "messages": [{"role": "user", "content": prompt, "images": [b64]}],
        }).encode("utf-8")
        data = _post_json_with_retry(
            lambda: urllib.request.Request(f"{ollama_url}/api/chat", data=payload, headers={"Content-Type": "application/json"}, method="POST"),
            timeout=90,
            label=f"Ollama({ollama_vlm})",
        )
        if data:
            raw_text = data.get("message", {}).get("content", "")

    return _parse_vlm_json(raw_text)


def _normalize_vlm_bbox(b: Any, tile_norm: list[float] | None = None) -> list[float] | None:
    while isinstance(b, list) and b and isinstance(b[0], list):
        b = b[0]
    if not isinstance(b, list) or len(b) != 4 or not all(isinstance(v, (int, float)) for v in b):
        return None
    x0, y0, x1, y1 = float(b[0]), float(b[1]), float(b[2]), float(b[3])
    max_x = max(x0, x1)
    max_y = max(y0, y1)
    if max_x > 1.0:
        sx = 1000.0 if max_x <= 1000.0 else max_x
        x0, x1 = x0 / sx, x1 / sx
    if max_y > 1.0:
        sy = 1000.0 if max_y <= 1000.0 else max_y
        y0, y1 = y0 / sy, y1 / sy
    x0, x1 = max(0.0, min(1.0, min(x0, x1))), max(0.0, min(1.0, max(x0, x1)))
    y0, y1 = max(0.0, min(1.0, min(y0, y1))), max(0.0, min(1.0, max(y0, y1)))
    if tile_norm:
        tx0, ty0, tx1, ty1 = tile_norm
        tw, th = tx1 - tx0, ty1 - ty0
        return [
            round(max(0.0, min(1.0, tx0 + x0 * tw)), 4),
            round(max(0.0, min(1.0, ty0 + y0 * th)), 4),
            round(max(0.0, min(1.0, tx0 + x1 * tw)), 4),
            round(max(0.0, min(1.0, ty0 + y1 * th)), 4),
        ]
    return [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)]


def vlm_extract_tile(tile_img, tile_norm: list[float], text_hints: list[dict], macro_context: str = "") -> dict[str, Any] | None:
    """Zoom-In pass: extract detailed symbols, instruments, valves, and local connections from a tile."""
    hints_str = ", ".join(h["text"] for h in text_hints[:60]) if text_hints else "None"
    prompt = (
        f"{_P_AND_ID_VLM_PROMPT}\n\n"
        f"MACRO CONTEXT (from full-page overview): {macro_context or 'N/A'}\n"
        f"OCR/TEXT HINTS IN THIS ZOOMED TILE: {hints_str}\n\n"
        "Return strict JSON with keys:\n"
        '{"equipment":[{"id":"tag","kind":"centrifugal_pump|vessel|tank|heat_exchanger|reactor|compressor|other","bbox":[x0,y0,x1,y1]}],\n'
        ' "components":[{"id":"tag","kind":"gate_valve|ball_valve|globe_valve|control_valve|relief_valve|check_valve|manual_valve|reducer","bbox":[x0,y0,x1,y1]}],\n'
        ' "instruments":[{"id":"tag","location":"field|dcs|main_panel","measures":"optional_target_id","bbox":[x0,y0,x1,y1]}],\n'
        ' "off_page_connectors":[{"id":"OPC-1","tag":"label","direction":"in|out","bbox":[x0,y0,x1,y1]}],\n'
        ' "lines":[{"id":"L1","line_number":"optional","from":"src_id","to":"dst_id"}],\n'
        ' "signals":[{"from":"inst_id","to":"target_id","type":"electrical|pneumatic|software"}]}\n'
        "CRITICAL RULES:\n"
        "1. Every item MUST have a valid [x0, y0, x1, y1] bbox normalized 0..1 within THIS tile.\n"
        "2. Trace EVERY visible solid pipe between adjacent equipment, valves, and off-page connectors into `lines` (`from` and `to` MUST match exact IDs in equipment/components/off_page_connectors).\n"
        "3. Trace EVERY dashed/dotted signal line between instruments, controllers (EFM/PLC/FIC/PIC), and control valves into `signals`."
    )
    parsed = _call_vlm_json(tile_img, prompt)
    if not parsed:
        return None
    for grp in ("equipment", "components", "instruments", "off_page_connectors"):
        for item in parsed.get(grp, []) or []:
            nb = _normalize_vlm_bbox(item.get("bbox"), tile_norm)
            item["bbox"] = nb
    return parsed


def _dedup_vlm_nodes(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate VLM-extracted nodes by normalized ID and close spatial proximity."""
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in items:
        nid = str(item.get("id") or item.get("tag") or "").strip()
        if not nid:
            continue
        norm_id = nid.lower().replace("-", "")
        if norm_id in seen_ids:
            continue
        bbox = item.get("bbox")
        if bbox and len(bbox) == 4:
            cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
            dup = False
            for ex in out:
                eb = ex.get("bbox")
                if eb and len(eb) == 4:
                    ex_cx, ex_cy = (eb[0] + eb[2]) / 2, (eb[1] + eb[3]) / 2
                    if ((ex_cx - cx) ** 2 + (ex_cy - cy) ** 2) ** 0.5 < 0.024:
                        dup = True
                        break
            if dup:
                continue
        seen_ids.add(norm_id)
        out.append(item)
    return out


def _draw_som_annotations(img, nodes_by_group: dict[str, list[dict[str, Any]]]):
    """Draw crisp Set-of-Mark bounding boxes and [ID] labels on a copy of img for visual connection tracing."""
    from PIL import ImageDraw, ImageFont

    annotated = img.copy().convert("RGB")
    draw = ImageDraw.Draw(annotated)
    w, h = annotated.size
    colors = {
        "equipment": (37, 99, 235),           # blue
        "components": (217, 119, 6),         # amber
        "instruments": (5, 150, 105),        # emerald
        "off_page_connectors": (219, 39, 119),  # magenta
    }
    try:
        font = ImageFont.truetype("arial.ttf", max(11, int(min(w, h) * 0.011)))
    except Exception:
        font = ImageFont.load_default()

    for grp, items in nodes_by_group.items():
        color = colors.get(grp, (100, 116, 139))
        for item in items:
            bbox = item.get("bbox")
            nid = str(item.get("id") or item.get("tag") or "").strip()
            if not nid or not bbox or len(bbox) != 4:
                continue
            x0, y0 = int(bbox[0] * w), int(bbox[1] * h)
            x1, y1 = int(bbox[2] * w), int(bbox[3] * h)
            if x1 <= x0 or y1 <= y0:
                continue
            draw.rectangle([x0, y0, x1, y1], outline=color, width=2)
            label = f"[{nid}]"
            tb = draw.textbbox((0, 0), label, font=font)
            tw, th = tb[2] - tb[0], tb[3] - tb[1]
            lx = max(0, min(w - tw - 6, x0))
            ly = max(0, y0 - th - 4) if y0 - th - 4 >= 0 else min(h - th - 4, y1 + 2)
            draw.rectangle([lx, ly, lx + tw + 6, ly + th + 4], fill=color)
            draw.text((lx + 3, ly + 1), label, fill=(255, 255, 255), font=font)
    return annotated


def _vlm_trace_connections_on_image(
    annotated_img,
    nodes_by_group: dict[str, list[dict[str, Any]]],
    scope_label: str,
) -> dict[str, Any]:
    """Ask VLM to visually trace ONLY real pipe, signal, and impulse connections between labeled nodes."""
    eq_ids = [str(x.get("id")) for x in nodes_by_group.get("equipment", []) if x.get("id")]
    cp_ids = [str(x.get("id")) for x in nodes_by_group.get("components", []) if x.get("id")]
    in_ids = [str(x.get("id")) for x in nodes_by_group.get("instruments", []) if x.get("id")]
    op_ids = [str(x.get("id") or x.get("tag")) for x in nodes_by_group.get("off_page_connectors", []) if (x.get("id") or x.get("tag"))]
    if len(eq_ids) + len(cp_ids) + len(in_ids) + len(op_ids) < 2:
        return {}

    prompt = (
        f"{_P_AND_ID_VLM_PROMPT}\n\n"
        f"VISUAL CONNECTION TRACING ({scope_label}):\n"
        "Every detected node has been marked on this image with a colored bounding box and `[ID]` label:\n"
        f"- Equipment (blue): {', '.join(eq_ids) or 'None'}\n"
        f"- Valves & Components (orange): {', '.join(cp_ids) or 'None'}\n"
        f"- Instruments (green): {', '.join(in_ids) or 'None'}\n"
        f"- Off-Page Connectors (magenta): {', '.join(op_ids) or 'None'}\n\n"
        "Trace EVERY visually observable connection in the drawing and return strict JSON:\n"
        '{"lines":[{"from":"src_id","to":"dst_id","line_number":"optional_pipe_spec"}],\n'
        ' "signals":[{"from":"src_id","to":"dst_id","type":"electrical|pneumatic|software|capillary"}],\n'
        ' "measures":[{"instrument":"inst_id","target":"eq_or_valve_id"}]}\n\n'
        "STRICT VISUAL TRACING RULES:\n"
        "1. Follow each solid process line step-by-step from node to node in the flow arrow direction (e.g. OPC -> V1 -> V2 -> Pump -> V3). Do NOT skip intermediate valves along a pipe.\n"
        "2. Follow each dashed/dotted/capillary instrument signal line between instruments, controllers, and control valves (`signals`).\n"
        "3. For each instrument bubble, trace its thin solid impulse/sensing line (or direct mounting) to the exact equipment or valve it monitors (`measures`).\n"
        "4. Check EVERY listed valve/component (especially relief valves PSV/TSV, bypass valves, and drain/vent valves) and trace the solid line connecting it to its parent vessel, valve, or off-page connector.\n"
        "5. ONLY output connections you can directly see drawn in this image. NEVER guess or invent connections by proximity alone."
    )
    return _call_vlm_json(annotated_img, prompt) or {}


def vlm_extract_pid_multiscale(full_img, tiles: list[dict[str, Any]], all_hints: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Zoom-Out (macro) + Zoom-In (high-DPI tiles) + Set-of-Mark Visual Connection Tracing."""
    # Pass 1: Zoom-Out overview (downscale to max 1800px for macro topology)
    overview = full_img.copy()
    overview.thumbnail((1800, 1800))
    macro_hints = ", ".join(h["text"] for h in all_hints[:80] if len(h.get("text", "")) >= 3)
    overview_prompt = (
        f"{_P_AND_ID_VLM_PROMPT}\n\n"
        f"TEXT HINTS: {macro_hints or 'None'}\n\n"
        "ZOOM-OUT OVERVIEW PASS: Identify all major Equipment, Off-Page Connectors, and primary Pipe Runs (from -> to) across the full sheet.\n"
        "Return strict JSON:\n"
        '{"equipment":[{"id":"tag","kind":"centrifugal_pump|vessel|tank|heat_exchanger|reactor|compressor|other","bbox":[x0,y0,x1,y1]}],\n'
        ' "off_page_connectors":[{"id":"OPC-1","tag":"label","direction":"in|out","bbox":[x0,y0,x1,y1]}],\n'
        ' "lines":[{"id":"L1","line_number":"optional","from":"src_id","to":"dst_id"}]}'
    )
    macro = _call_vlm_json(overview, overview_prompt) or {}
    for grp in ("equipment", "off_page_connectors"):
        for item in macro.get(grp, []) or []:
            nb = _normalize_vlm_bbox(item.get("bbox"))
            item["bbox"] = nb
    if not macro and not (os.environ.get("GEMINI_API_KEY") or os.environ.get("OPENAI_API_KEY") or os.environ.get("OLLAMA_VISION_MODEL") or os.environ.get("OLLAMA_MODEL")):
        return None

    merged: dict[str, Any] = {
        "equipment": list(macro.get("equipment", []) or []),
        "components": [],
        "instruments": [],
        "off_page_connectors": list(macro.get("off_page_connectors", []) or []),
        "lines": list(macro.get("lines", []) or []),
        "signals": [],
        "measures": [],
    }
    macro_eq_names = ", ".join(str(e.get("id")) for e in merged["equipment"] if e.get("id"))

    # Pass 2: Zoom-In tiles (extract all symbols, valves, instruments, and local connections)
    for tile in tiles:
        tx0, ty0, tx1, ty1 = tile["norm"]
        tile_hints = [
            h for h in all_hints
            if tx0 <= (h["bbox"][0] + h["bbox"][2]) / 2 <= tx1 and ty0 <= (h["bbox"][1] + h["bbox"][3]) / 2 <= ty1
        ]
        res = vlm_extract_tile(tile["img"], tile["norm"], tile_hints, macro_context=macro_eq_names)
        if not res:
            continue
        for k in ("equipment", "components", "instruments", "off_page_connectors", "lines", "signals"):
            merged[k].extend(res.get(k, []) or [])

    if not any(merged[k] for k in ("equipment", "components", "instruments")):
        return None

    # Backfill missing bboxes from TrueType/OCR hints BEFORE Pass 3 Set-of-Mark so all nodes get [ID] labels
    def _backfill_bbox(tag_str: str) -> list[float] | None:
        t_norm = re.sub(r"[\s\-_]+", "", tag_str.lower())
        if not t_norm:
            return None
        for r in all_hints:
            r_norm = re.sub(r"[\s\-_]+", "", str(r.get("text") or "").lower())
            if r_norm and (r_norm == t_norm or t_norm in r_norm):
                b = r.get("bbox")
                if isinstance(b, list) and len(b) == 4 and any(v > 0 for v in b):
                    return [round(max(0.0, min(1.0, float(v))), 4) for v in b]
        return None

    for grp in ("equipment", "components", "instruments", "off_page_connectors"):
        for item in merged[grp]:
            if not item.get("bbox"):
                nid = str(item.get("id") or item.get("tag") or "").strip()
                if nid:
                    item["bbox"] = _backfill_bbox(nid)

    # Deduplicate nodes before Pass 3 visual tracing
    nodes_by_group = {
        "equipment": _dedup_vlm_nodes(merged["equipment"]),
        "components": _dedup_vlm_nodes(merged["components"]),
        "instruments": _dedup_vlm_nodes(merged["instruments"]),
        "off_page_connectors": _dedup_vlm_nodes(merged["off_page_connectors"]),
    }
    for k, vals in nodes_by_group.items():
        merged[k] = vals

    # Pass 3: Set-of-Mark Visual Connection Tracing (full annotated sheet + dense annotated tiles)
    annotated_full = _draw_som_annotations(full_img, nodes_by_group)
    full_view = annotated_full.copy()
    full_view.thumbnail((2400, 2400))
    traced_full = _vlm_trace_connections_on_image(full_view, nodes_by_group, "Full Sheet Overview")
    merged["lines"].extend(traced_full.get("lines", []) or [])
    merged["signals"].extend(traced_full.get("signals", []) or [])
    merged["measures"].extend(traced_full.get("measures", []) or [])

    w, h = full_img.size
    total_nodes = sum(len(v) for v in nodes_by_group.values())
    trace_tiles = slice_image_tiles(full_img, rows=3, cols=3, overlap=0.15) if total_nodes > 35 else tiles
    for tile in trace_tiles:
        tx0, ty0, tx1, ty1 = tile["norm"]
        # Filter nodes that fall inside this tile (with small margin)
        tile_nodes: dict[str, list[dict[str, Any]]] = {}
        total_in_tile = 0
        for grp, items in nodes_by_group.items():
            sub = []
            for item in items:
                b = item.get("bbox")
                if b and len(b) == 4:
                    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
                    if (tx0 - 0.10) <= cx <= (tx1 + 0.10) and (ty0 - 0.10) <= cy <= (ty1 + 0.10):
                        sub.append(item)
            tile_nodes[grp] = sub
            total_in_tile += len(sub)
        if total_in_tile < 2:
            continue
        crop_box = (int(tx0 * w), int(ty0 * h), int(tx1 * w), int(ty1 * h))
        tile_annotated = annotated_full.crop(crop_box)
        traced_tile = _vlm_trace_connections_on_image(tile_annotated, tile_nodes, f"Zoomed Tile {tile['name']}")
        merged["lines"].extend(traced_tile.get("lines", []) or [])
        merged["signals"].extend(traced_tile.get("signals", []) or [])
        merged["measures"].extend(traced_tile.get("measures", []) or [])

    return merged


def extract_pdf_vector_segments(page) -> list[dict[str, Any]]:
    """Extract normalized (0..1) vector pipe/signal polylines from a PDF page via pypdfium2."""
    import pypdfium2.raw as c

    w, h = page.get_size()
    if w <= 0 or h <= 0:
        return []
    count = c.FPDFPage_CountObjects(page.raw)
    segs: list[dict[str, Any]] = []
    for i in range(count):
        obj = c.FPDFPage_GetObject(page.raw, i)
        if c.FPDFPageObj_GetType(obj) != 2:  # FPDF_PAGEOBJ_PATH
            continue
        n = c.FPDFPath_CountSegments(obj)
        if n < 2 or n > 40:
            continue
        m = c.FS_MATRIX()
        c.FPDFPageObj_GetMatrix(obj, ctypes.byref(m))
        is_dashed = c.FPDFPageObj_GetDashCount(obj) > 0
        pts: list[tuple[float, float]] = []
        for j in range(n):
            seg = c.FPDFPath_GetPathSegment(obj, j)
            fx, fy = ctypes.c_float(), ctypes.c_float()
            c.FPDFPathSegment_GetPoint(seg, ctypes.byref(fx), ctypes.byref(fy))
            wx = (fx.value * m.a + fy.value * m.c + m.e) / w
            wy = 1.0 - (fx.value * m.b + fy.value * m.d + m.f) / h
            pts.append((wx, wy))
        length = sum(((pts[k + 1][0] - pts[k][0]) ** 2 + (pts[k + 1][1] - pts[k][1]) ** 2) ** 0.5 for k in range(len(pts) - 1))
        if length < 0.018:
            continue
        # Ignore outer drawing borders / title block / notes column
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        if max(xs) > 0.97 and min(xs) < 0.03:
            continue
        if min(xs) > 0.80 or min(ys) > 0.88 or max(ys) < 0.03:
            continue
        segs.append({"pts": pts, "is_dashed": is_dashed})
    return segs


def trace_vector_connections(
    segments: list[dict[str, Any]],
    nodes_by_group: dict[str, list[dict[str, Any]]],
) -> dict[str, list[dict[str, Any]]]:
    """Deterministically trace pipe/signal connections between bbox-placed nodes along PDF vector paths."""
    if not segments:
        return {"lines": [], "signals": [], "measures": []}

    def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
        return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5

    def _bbox_dist(pt: tuple[float, float], bbox: list[float]) -> float:
        dx = max(bbox[0] - pt[0], 0.0, pt[0] - bbox[2])
        dy = max(bbox[1] - pt[1], 0.0, pt[1] - bbox[3])
        return (dx * dx + dy * dy) ** 0.5

    def _seg_dist(pt: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
        dx, dy = b[0] - a[0], b[1] - a[1]
        lsq = dx * dx + dy * dy
        if lsq == 0:
            return _dist(pt, a), 0.0
        t = max(0.0, min(1.0, ((pt[0] - a[0]) * dx + (pt[1] - a[1]) * dy) / lsq))
        return _dist(pt, (a[0] + t * dx, a[1] + t * dy)), t

    def _poly_dist(pt: tuple[float, float], pts: list[tuple[float, float]]) -> tuple[float, float]:
        tot = sum(_dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))
        if tot == 0:
            return _dist(pt, pts[0]), 0.0
        bd, bs, acc = 999.0, 0.0, 0.0
        for i in range(len(pts) - 1):
            sl = _dist(pts[i], pts[i + 1])
            d, t = _seg_dist(pt, pts[i], pts[i + 1])
            if d < bd:
                bd, bs = d, (acc + t * sl) / tot
            acc += sl
        return bd, bs

    placed: list[dict[str, Any]] = []
    for grp, items in nodes_by_group.items():
        for it in items:
            b = it.get("bbox")
            nid = str(it.get("id") or it.get("tag") or "").strip()
            if nid and isinstance(b, list) and len(b) == 4:
                placed.append({"id": nid, "grp": grp, "bbox": b, "cx": (b[0] + b[2]) / 2, "cy": (b[1] + b[3]) / 2})

    if len(placed) < 2:
        return {"lines": [], "signals": [], "measures": []}

    snap = 0.014
    proc_splits = [(n["cx"], n["cy"]) for n in placed if n["grp"] in ("equipment", "off_page_connectors")]

    def _has_split(pt: tuple[float, float]) -> bool:
        return any(_dist(pt, sp) <= snap * 2.2 for sp in proc_splits)

    # Merge connected solid polylines unless separated by equipment/OPC
    solid_runs = [list(s["pts"]) for s in segments if not s["is_dashed"]]
    merged_solid: list[list[tuple[float, float]]] = []
    used = [False] * len(solid_runs)
    for i, base in enumerate(solid_runs):
        if used[i]:
            continue
        used[i] = True
        pts = list(base)
        changed = True
        while changed:
            changed = False
            for j, other in enumerate(solid_runs):
                if used[j]:
                    continue
                if not _has_split(pts[-1]) and _dist(pts[-1], other[0]) <= snap:
                    pts.extend(other[1:])
                    used[j] = True
                    changed = True
                elif not _has_split(pts[-1]) and _dist(pts[-1], other[-1]) <= snap:
                    pts.extend(reversed(other[:-1]))
                    used[j] = True
                    changed = True
                elif not _has_split(pts[0]) and _dist(pts[0], other[-1]) <= snap:
                    pts = list(other[:-1]) + pts
                    used[j] = True
                    changed = True
                elif not _has_split(pts[0]) and _dist(pts[0], other[0]) <= snap:
                    pts = list(reversed(other[1:])) + pts
                    used[j] = True
                    changed = True
        merged_solid.append(pts)

    proc_nodes = [n for n in placed if n["grp"] in ("equipment", "components", "off_page_connectors")]
    inst_nodes = [n for n in placed if n["grp"] == "instruments"]

    lines_out: list[dict[str, Any]] = []
    measures_out: list[dict[str, Any]] = []
    seen_edges: set[tuple[str, str]] = set()

    # Map nodes along each merged solid polyline and emit adjacent node-to-node edges
    run_proc_nodes: list[list[tuple[float, dict[str, Any]]]] = []
    for pts in merged_solid:
        on_run: list[tuple[float, dict[str, Any]]] = []
        for n in proc_nodes:
            d_line, pos_t = _poly_dist((n["cx"], n["cy"]), pts)
            d_end = min(_bbox_dist(pts[0], n["bbox"]), _bbox_dist(pts[-1], n["bbox"]))
            tol = 0.032 if n["grp"] == "equipment" else 0.022
            if min(d_line, d_end) <= tol:
                on_run.append((pos_t, n))
        on_run.sort(key=lambda x: x[0])
        run_proc_nodes.append(on_run)
        for k in range(len(on_run) - 1):
            a_id, b_id = on_run[k][1]["id"], on_run[k + 1][1]["id"]
            if a_id != b_id and (a_id, b_id) not in seen_edges:
                seen_edges.add((a_id, b_id))
                lines_out.append({"from": a_id, "to": b_id})

        # Link instruments whose impulse line touches this pipe run to the nearest process node on the run
        if on_run:
            for ins in inst_nodes:
                d_ins, pos_i = _poly_dist((ins["cx"], ins["cy"]), pts)
                if d_ins <= 0.025:
                    near_p = min(on_run, key=lambda pair: abs(pair[0] - pos_i))[1]
                    measures_out.append({"instrument": ins["id"], "target": near_p["id"]})

    # Resolve T-junctions between merged solid runs
    for i, pts in enumerate(merged_solid):
        if not run_proc_nodes[i]:
            continue
        for end_pt, end_node in ((pts[0], run_proc_nodes[i][0][1]), (pts[-1], run_proc_nodes[i][-1][1])):
            for j, other_pts in enumerate(merged_solid):
                if i == j or not run_proc_nodes[j]:
                    continue
                d_pipe, _ = _poly_dist(end_pt, other_pts)
                if d_pipe <= 0.020:
                    near_other = min(run_proc_nodes[j], key=lambda pair: _dist(end_pt, (pair[1]["cx"], pair[1]["cy"])))[1]
                    if near_other["id"] != end_node["id"] and (end_node["id"], near_other["id"]) not in seen_edges and (near_other["id"], end_node["id"]) not in seen_edges:
                        seen_edges.add((end_node["id"], near_other["id"]))
                        lines_out.append({"from": end_node["id"], "to": near_other["id"]})

    # Dashed signal lines
    signals_out: list[dict[str, Any]] = []
    seen_sigs: set[tuple[str, str]] = set()
    for s in segments:
        if not s["is_dashed"]:
            continue
        pts = s["pts"]
        src = min(placed, key=lambda n: _bbox_dist(pts[0], n["bbox"]))
        dst = min(placed, key=lambda n: _bbox_dist(pts[-1], n["bbox"]))
        if _bbox_dist(pts[0], src["bbox"]) <= 0.028 and _bbox_dist(pts[-1], dst["bbox"]) <= 0.028:
            if src["id"] != dst["id"] and (src["id"], dst["id"]) not in seen_sigs:
                seen_sigs.add((src["id"], dst["id"]))
                signals_out.append({"from": src["id"], "to": dst["id"], "type": "electrical"})

    return {"lines": lines_out, "signals": signals_out, "measures": measures_out}


WIN_OCR_SCRIPT = SCRIPTS_DIR / "win_ocr.ps1"


def win_ocr_image(img) -> list[dict[str, Any]]:
    """Run built-in Windows.Media.Ocr on a PIL image (zero external deps on Windows)."""
    if sys.platform != "win32" or not WIN_OCR_SCRIPT.exists():
        return []
    import subprocess
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        img.save(tmp_path, format="PNG")
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(WIN_OCR_SCRIPT), "-ImagePath", str(tmp_path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return []
        data = json.loads(proc.stdout.strip())
        return data if isinstance(data, list) else []
    except Exception:
        return []
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass


def normalize_pdf(
    pdf_path: Path,
    out_dir: Path | None = None,
    dpi: int = 250,
    save_tiles: bool = False,
    page_indices: list[int] | None = None,
) -> list[dict[str, Any]]:
    """Probe, route, and normalize a P&ID PDF into unified {text, bbox} runs and optional tiles."""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(pdf_path))
    results: list[dict[str, Any]] = []
    if out_dir and save_tiles:
        out_dir.mkdir(parents=True, exist_ok=True)
    try:
        indices = page_indices if page_indices is not None else list(range(len(doc)))
        for idx in indices:
            probe = probe_page(doc, idx)
            runs = text_runs(str(pdf_path), idx + 1)
            annots = extract_pdf_annotations(doc[idx], probe.width_pt, probe.height_pt)
            combined_runs = runs + annots
            garbled = is_garbled_text(runs)
            needs_tiles = garbled or len(combined_runs) < 8 or probe.page_class in ("vector_outlined", "raster")

            tile_meta: list[dict[str, Any]] = []
            text_source = "truetype+annots"
            if needs_tiles:
                bitmap = doc[idx].render(scale=dpi / 72.0)
                pil_img = bitmap.to_pil()
                tiles = slice_image_tiles(pil_img, rows=2, cols=2, overlap=0.12)
                w, h = pil_img.size
                if garbled:
                    combined_runs = list(annots)
                    text_source = "garbled_rerouted"
                if pid_ocr.available() or sys.platform == "win32":
                    ocr_runs = []
                    for t in tiles:
                        tx0, ty0, _, _ = t["norm"]
                        boxes = pid_ocr.ocr_image(t["img"]) if pid_ocr.available() else win_ocr_image(t["img"])
                        for box in boxes:
                            bx0, by0, bx1, by1 = box["bbox"]
                            ocr_runs.append({
                                "text": box["text"],
                                "bbox": [round(tx0 + bx0 / w, 4), round(ty0 + by0 / h, 4), round(tx0 + bx1 / w, 4), round(ty0 + by1 / h, 4)],
                                "source": "ocr",
                            })
                    if ocr_runs:
                        combined_runs.extend(ocr_runs)
                        text_source = "ocr"
                for t in tiles:
                    t_info: dict[str, Any] = {"name": t["name"], "norm": t["norm"]}
                    if out_dir and save_tiles:
                        t_path = out_dir / f"page_{idx + 1:02d}_{t['name']}.png"
                        t["img"].save(t_path)
                        t_info["image"] = str(t_path)
                    tile_meta.append(t_info)

            page_rec = {
                "page": idx + 1,
                "page_class": probe.page_class,
                "garbled_detected": garbled,
                "text_source": text_source,
                "annotation_count": len(annots),
                "runs": combined_runs,
                "tiles": tile_meta,
            }
            if out_dir:
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / f"page_{idx + 1:02d}_normalized.json").write_text(json.dumps(page_rec, indent=2), encoding="utf-8")
            results.append(page_rec)
    finally:
        doc.close()
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf", type=Path, help="Input P&ID PDF file")
    ap.add_argument("--out", type=Path, required=True, help="Output directory for normalized JSON & tiles")
    ap.add_argument("--dpi", type=int, default=250, help="Render DPI for SHX/raster pages")
    ap.add_argument("--tiles", action="store_true", help="Save overlapping PNG tiles for SHX/raster pages")
    args = ap.parse_args()
    pages = normalize_pdf(args.pdf, out_dir=args.out, dpi=args.dpi, save_tiles=args.tiles)
    for p in pages:
        print(f"Page {p['page']}: class={p['page_class']} source={p['text_source']} runs={len(p['runs'])} annots={p['annotation_count']} tiles={len(p['tiles'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
