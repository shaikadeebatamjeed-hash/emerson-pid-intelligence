# P&ID Knowledge Studio — Project Technical Report

**Repository:** `PID-to-Knowledge-Graph`  
**Base Upstream:** [`ScottDuncanAI/PID-to-Knowledge-Graph`](https://github.com/ScottDuncanAI/PID-to-Knowledge-Graph)  
**Version:** `0.2.0` (Studio & Hybrid PDF/DXF Extensions)

---

## 1. Project Overview

**P&ID Knowledge Studio** turns Piping and Instrumentation Diagrams (P&IDs)—in **DXF**, **digital CAD PDF**, or **scanned/SHX PDF** formats—into a structured, queryable **Process Knowledge Graph** (`Equipment`, `Component`, `Instrument`, `PipeSegment`, `ControlLoop`, `OffPageConnector`) connected by topological relationships (`FLOWS_TO`, `MEASURES`, `SIGNAL_TO`, `MEMBER_OF`, `PART_OF`).

Instead of treating P&IDs as flat images or unindexed CAD files, the workbench enables process, instrumentation, and safety engineers to:
- Visually inspect extracted plant topology in an interactive CAD-coordinate or hierarchical graph canvas.
- Trace **upstream/downstream** flow paths, **LOTO isolation valves**, **nearest instruments**, and **critical assets**.
- Query the plant using a **domain-guarded AI Assistant** or **read-only DuckDB SQL**.
- Edit nodes/edges live, compare revisions (**MOC Diff**), verify QA warnings, and export to **CSV**, **DEXPI 2.0.1 XML**, **GraphML**, and **JSON**.

---

## 2. System Architecture

```mermaid
flowchart LR
    A["Input Drawing\n(.dxf / .pdf)"] --> B{"Format & PDF\nRouter"}
    B -->|".dxf (Zero-Token)"| C["pidkg/dxf.py\nBlock BBox + T-Junctions"]
    B -->|".pdf Tier 1/2"| D["pypdfium2 + OCR\nTrueType / Annots / RapidOCR / WinOCR"]
    B -->|".pdf Tier 3"| E["pdf_normalizer.py\n3-Pass VLM + Set-of-Mark"]
    B -->|".pdf Vector Paths"| F["extract_pdf_vector_segments\n+ trace_vector_connections"]
    C --> G["PageExtraction JSON"]
    D --> G
    E --> G
    F --> G
    G --> H["pidkg/build.py\nGraph Builder & ISA-5.1 Loops"]
    H --> I["Storage & QA\ngraph.json | graph.duckdb | summary.md | qa_report.md"]
    I --> J["studio.py HTTP Server\nAuth + Queue + Query + AI + Export"]
    J --> K["Web UI\nhome.html | index.html | login.html | signup.html"]
```

### Key Layers

1. **Web Frontend (`skills/pid-to-kg/scripts/studio/`)**:
   - `home.html`: Editorial landing page with live plant preview cards (CAD-coordinate mini-graphs) and direct project launch.
   - `index.html`: Main Studio workbench featuring a multi-tab project workspace, Plant Explorer & layer visibility toggles, interactive pan/zoom canvas with zoom-adaptive arrows, live **Edit Graph** mode, **Ingestion Queue** for multi-page PDFs, Light/Dark themes, and right-hand Inspector / AI Assistant / Query / Summary / QA Report tabs.
   - `login.html` & `signup.html`: Session-cookie authentication backed by SQLite (`work/auth.db`), isolating each user's workspace under `work/users/user_<id>/`.

2. **Backend Server (`skills/pid-to-kg/scripts/studio.py`)**:
   - Built on Python's `ThreadingHTTPServer` (`BaseHTTPRequestHandler`) with zero external web-framework dependencies.
   - Manages project CRUD (`/api/projects`, `/api/project`, `/api/delete-project`, `/api/clear-projects`), background per-page PDF ingestion (`/api/upload`, `/api/queue`), live graph editing (`/api/edit`), revision comparison (`/api/diff`), QA verification (`/api/qa-verify`), graph/SQL querying (`/api/query`), AI Assistant (`/api/assistant`), and multi-format export (`/api/export`).

3. **DXF Extraction Engine (`skills/pid-to-kg/scripts/pidkg/dxf.py`)**:
   - Zero-token `ezdxf` parser extracting `INSERT` blocks, attributes (`TAG`, `NAME`, `SIZE`), `TEXT`/`MTEXT`, and `LINE`/`LWPOLYLINE`/`POLYLINE` geometry.
   - Computes world-space `INSERT` block bounding boxes (`_insert_world_bbox`), merges polylines across equipment/OPC splits, resolves T-junctions (`_resolve_t_junction`) for branch pipes, and links inline/nearby instruments.

4. **3-Tier Hybrid PDF Extraction Engine (`skills/pid-to-kg/scripts/pdf_normalizer.py` + `studio.py`)**:
   - **Tier 1 (Vector Text & Annotations)**: Extracts TrueType text runs (`pidkg/pdf.py`) and PDF annotations (`extract_pdf_annotations`), while detecting garbled MicroStation custom-glyph encodings (`is_garbled_text`).
   - **Tier 2 (High-DPI Tiling + OCR)**: Renders pages at `300 DPI`, slices overlapping tiles (`2x2` or `2x3`), and runs `RapidOCR` (or Windows built-in `win_ocr.ps1` fallback) when text is missing or garbled.
   - **Tier 3 (Multi-Scale VLM + Set-of-Mark Visual Connection Tracing)**:
     - *Pass 1 (Macro Overview)*: Full sheet downscaled to `1800px` for major equipment, off-page connectors, and macro flow.
     - *Pass 2 (Zoom-In Tiles)*: High-DPI overlapping tiles extract valves, instruments, and local connections, followed by `all_hints` bbox backfill and spatial deduplication (`_dedup_vlm_nodes`).
     - *Pass 3 (Set-of-Mark Visual Tracing)*: Draws color-coded bounding boxes and `[ID]` pills onto the sheet (`_draw_som_annotations`) and traces visible `lines`, `signals`, and `measures` on the full sheet (`2400px`) and zoomed tiles (`3x3` grid for dense sheets with `> 35` nodes).
   - **Deterministic PDF Vector-Path Tracing**: Extracts `FPDF_PAGEOBJ_PATH` line geometry via `pypdfium2.raw` (`extract_pdf_vector_segments`) and snaps pipe/signal runs to VLM-detected node bboxes (`trace_vector_connections`), combining deterministic CAD geometry with VLM visual tracing.

5. **Knowledge Graph Builder, QA & Storage (`skills/pid-to-kg/scripts/pidkg/`)**:
   - `build.py` & `loops.py`: Merges multi-page extractions, builds pipe segments, pairs off-page connectors, and assembles ISA-5.1 control loops.
   - `qa.py`: Flags errors (`unresolved_reference`) and warnings (`component_not_connected`, `instrument_not_located`, `unmatched_off_page`, etc.).
   - `store.py`, `summary.py`, `export.py`: Writes `graph.json`, `graph.duckdb` (with `upstream`/`downstream` recursive SQL support), `summary.md`, `qa_report.md`, and **DEXPI 2.0.1 XML** / **GraphML** / **CSV**.

---

## 3. Installation & Setup

### Prerequisites
- **Python 3.10+** (Python 3.12 recommended if using optional `rapidocr-onnxruntime`; Windows OCR works out-of-the-box on Windows).
- Git (optional, for cloning).

### Local Setup

```bash
git clone https://github.com/saivardhankundala2005-sys/PID-to-Knowledge-Graph.git
cd PID-to-Knowledge-Graph

# Install Studio & pipeline dependencies
pip install -r skills/pid-to-kg/scripts/requirements.txt

# Install dev/test dependencies (includes pytest & lxml for DEXPI/tests)
pip install -e ".[dev]"
```

### Running the Studio Server

```bash
# PowerShell (Windows)
$env:GEMINI_API_KEY = "your-gemini-api-key"
python skills/pid-to-kg/scripts/studio.py --port 8766

# Bash (macOS / Linux)
export GEMINI_API_KEY="your-gemini-api-key"
python skills/pid-to-kg/scripts/studio.py --port 8766
```

- Home Page: `http://127.0.0.1:8766/`
- Workbench: `http://127.0.0.1:8766/studio`
- `--no-browser` can be passed to disable auto-opening the browser.

### Docker Setup

```bash
docker build -t pid-knowledge-studio .
docker run -p 8765:8765 -e GEMINI_API_KEY="your-gemini-api-key" pid-knowledge-studio
```

### Running Tests

```bash
python -m pytest -v
```

---

## 4. API Keys & Models Used

Studio supports **three LLM/VLM providers** plus a **zero-key deterministic mode** (for DXF files and deterministic graph queries):

| Environment Variable | Default / Example | Used For |
| :--- | :--- | :--- |
| `GEMINI_API_KEY` | *(required for Gemini)* | PDF Tier 3 VLM extraction & AI Engineering Assistant |
| `GEMINI_MODEL` | `gemini-2.5-flash` (auto-falls back to `gemini-2.0-flash` on `503`/`429` in PDF extraction) | Gemini Vision & Text calls |
| `OPENAI_API_KEY` | *(optional alternative)* | OpenAI-compatible Vision & Chat completions |
| `OPENAI_MODEL` | `gpt-4o-mini` | OpenAI Vision & Text calls |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | Custom OpenAI-compatible endpoints |
| `OLLAMA_VISION_MODEL` | *(optional local VLM)* | Local Vision extraction via Ollama (`/api/chat`) |
| `OLLAMA_MODEL` | *(optional local LLM)* | Local AI Assistant (and VLM fallback if `OLLAMA_VISION_MODEL` unset) |
| `OLLAMA_HOST` | `http://127.0.0.1:11434` | Local Ollama server URL |
| `PORT` | `8765` (CLI `--port` overrides) | Studio HTTP server port |

**Notes:**
- **DXF files** require **zero API keys** (100% deterministic `ezdxf` parsing).
- **AI Assistant Guardrails**: Off-topic/non-P&ID prompts are rejected; P&ID queries are grounded in the active graph's nodes, edges, criticality scores, nearest instruments, and LOTO isolation paths. If no LLM API key is set, the AI Assistant falls back to deterministic graph reasoning.

---

## 5. What Changed From the Upstream (`ScottDuncanAI/PID-to-Knowledge-Graph`) Repository

The upstream repository (`97e27f6`) was a **Claude Code CLI skill** focused on offline batch PDF-to-KG conversion. Our fork transformed it into a full **interactive web workbench & hybrid multi-CAD extraction platform**:

| Area | Upstream (`ScottDuncanAI/PID-to-Knowledge-Graph`) | Our Fork (`0.2.0`) |
| :--- | :--- | :--- |
| **User Interface** | CLI scripts only (`probe_pdf.py`, `render_pages.py`, `build_kg.py`) | Full **P&ID Knowledge Studio** web app (`home.html`, `index.html`, `login.html`, `signup.html`) with multi-tab workspace, Light/Dark themes, and expandable sidebars |
| **Authentication & Multi-User** | None | SQLite user accounts (`work/auth.db`), session cookies, and isolated per-user project workspaces |
| **PDF Ingestion Pipeline** | Claude Code reads rendered PNG tiles manually | Automated **3-Tier Hybrid Pipeline** (`pdf_normalizer.py`): TrueType/annotations + garbled-font detection + OCR + 3-Pass VLM (Macro + Tiles + **Set-of-Mark Visual Tracing**) + **deterministic PDF vector-path tracing** + background multi-page queue |
| **DXF Parser (`pidkg/dxf.py`)** | Basic `INSERT` center snapping & simple polyline merging | World-space `INSERT` block bounding-box snapping, **T-junction resolution**, fixed inline instrument `MEASURES` references, and DigitizePID sample fixtures |
| **Graph Editing & MOC** | Read-only generated graphs | Live **Edit Graph** mode (add/delete nodes & edges, reverse flow direction) + **MOC Diff** revision comparison + audit log |
| **AI Assistant** | None (manual `kg_query.py` / `summary.md`) | Built-in **P&ID Criticality & Engineering AI** (Nearest Instrument, Criticality Ranking, LOTO Isolation, HAZOP Study) with domain guardrails & Gemini/OpenAI/Ollama support |
| **QA & Exports** | Markdown `qa_report.md` & CLI exports | Interactive QA warning verification (`qa_verified.json`), one-click **CSV**, **DEXPI 2.0.1 XML**, **GraphML**, and **JSON** downloads |
| **Deployment** | Local Python scripts | Added `Dockerfile` & `.dockerignore` for containerized deployment |

---

## 6. Known Limitations

1. **VLM API Dependency & Rate Limits for Scanned/SHX PDFs**:
   - While CAD PDFs with vector paths benefit from deterministic line tracing, **scanned raster PDFs** and **symbol/tag recognition** still rely on VLM API calls (`10–18` calls per dense page). Heavy multi-page PDFs can hit upstream `429`/`503` spikes (mitigated by 5x retry/backoff and `gemini-2.0-flash` fallback, but latency increases under load).
2. **Dense-Sheet Visual Clutter (>120 Nodes)**:
   - On ultra-dense A0/A1 drawings (`150+` tags), Set-of-Mark `[ID]` boxes can occasionally overlap nearby symbols or small dashed signal lines, causing occasional missed `SIGNAL_TO` edges.
3. **Cross-Sheet Off-Page Matching**:
   - Multi-page PDFs are currently processed into separate per-page projects in the Studio ingestion queue so users can inspect each sheet immediately; cross-sheet off-page connector linking requires combining sheets in a single multi-page `build_graph` run.
4. **Control Logic Outside the Drawing**:
   - Interlocks, PLC/DCS software logic, and cause-and-effect matrices that are not drawn on the P&ID cannot be inferred from the diagram alone.
5. **No Automated Browser/UI Test Suite**:
   - Backend endpoints, DXF, PDF probing, ISA parsing, and KG building are covered by `pytest`, while frontend canvas interactions in `index.html` are verified manually.

---

## 7. Suggestions to Improve

1. **Custom Fine-Tuned Symbol Detector (YOLO / RT-DETR) for Tier 2**:
   - Replace/augment VLM Pass 2 symbol detection with a lightweight local YOLO model trained on ISA-5.1 + DigitizePID symbols. This would cut VLM API calls by ~60%, eliminate bounding-box drift, and run in seconds per page.
2. **Vector Line-Style & Arrowhead Classifier for PDFs**:
   - Enhance `extract_pdf_vector_segments` to detect filled triangle arrowheads and line-thickness/dash-pattern attributes directly from `pypdfium2` paths so flow direction (`from -> to`) and dashed `SIGNAL_TO` lines are 100% deterministic on CAD PDFs.
3. **Plant-Level Multi-Sheet Graph Merge in Studio**:
   - Add a **"Merge Selected Sheets into Plant KG"** action in the Studio UI so individually queued PDF pages can be unified into one cross-sheet plant graph with automatic `OffPageConnector` pairing.
4. **Enterprise Auth, RBAC & Persistent Graph DB**:
   - Replace single-node SQLite + local `work/` folders with PostgreSQL/S3 (or Neo4j/Memgraph) and SSO/OIDC authentication for multi-team enterprise deployments.
5. **Async Worker Queue & WebSockets**:
   - Move PDF extraction out of in-process background threads into a dedicated task queue (e.g., Celery/RQ/FastAPI) with WebSocket progress streaming.
