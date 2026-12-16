# Changelog

## 0.2.0 (Studio & Hybrid PDF/DXF Extensions)

- **P&ID Knowledge Studio (`studio.py` + `studio/*.html`)**: Interactive web workbench with Editorial Home Page (`home.html`), multi-tab Graph Workbench (`index.html`), Dark/Light themes, per-user SQLite auth (`login.html`, `signup.html`), and Docker support (`Dockerfile`).
- **3-Tier Unified PDF Pipeline (`pdf_normalizer.py`)**:
  - Multi-CAD routing for TrueType text, PDF annotations, garbled MicroStation encodings, SHX stroked fonts, and raster scans.
  - Multi-scale VLM extraction (Macro Overview + High-DPI Tiles + Pass 3 Set-of-Mark Visual Connection Tracing) with `gemini-2.5-flash` -> `gemini-2.0-flash` fallback, retry/backoff, and `3x3` dense-sheet tiling.
  - Deterministic PDF vector-path segment extraction & T-junction tracing (`pypdfium2`) combined with VLM results.
  - Per-page background ingestion queue with live progress.
- **Enhanced DXF Extraction (`pidkg/dxf.py`)**: World-space `INSERT` block bounding-box snapping, T-junction resolution for branch pipes, and fixed inline instrument `MEASURES` references.
- **Engineering Workbench Features**: Live Graph Edit Mode, MOC Diff between revisions, QA warning verification persistence, domain-guarded P&ID AI Assistant (Gemini / OpenAI / Ollama + deterministic graph fallback), and CSV / DEXPI XML / GraphML / JSON exports.

## 0.1.0 (unreleased)

First release.

- Page classification for vector (with or without a text layer), scanned and hybrid PDFs.
- `--pages` on the probe picks the P&ID pages out of a longer document, such as a permit application; later steps use only those pages.
- OCR is optional and installs only on Python 3.10–3.12, where its package is available; the skill runs without it on newer Python.
- Rendering adapts to the drawing:
  - orientation is detected automatically;
  - resolution is chosen from the measured text size;
  - pages are cut into overlapping tiles with blank-tile detection.
- Deterministic hints from the PDF text layer or OCR (RapidOCR), used to flag possible missed tags.
- Extraction schema and procedure for Claude's visual reading of each sheet.
- Graph builder:
  - merges items across sheets by tag;
  - expands pipe runs into segments, including tees and taps;
  - pairs off-page connectors;
  - locates instruments;
  - infers ISA-5.1 control loops, including relays, cascades, interlocks and VFD drives;
  - derives equipment-level flow.
- Outputs:
  - `graph.json`, the canonical graph;
  - `graph.duckdb`, with views and the `upstream`/`downstream` macros;
  - `summary.md`, for LLM context;
  - `qa_report.md`;
  - `graph.dexpi.xml`, DEXPI 2.0.1 native XML written on every build, validated against the official XSD and the DEXPI `Core`/`Plant` model, with `dexpi_export_report.md` covering every node and edge;
  - `export.py <kg> dexpi` re-exports an existing `graph.json` with the same code.
- The DEXPI export is an add-on. `graph.json`, `graph.duckdb`, `summary.md`, `qa_report.md` and the GraphML and Neo4j exports are unchanged, including their `dexpi_class` values. The exporter picks concrete DEXPI 2.0.1 classes from each node's `kind`, and a failed DEXPI export never changes the build's exit status.
- `kg_query.py` CLI, GraphML and Neo4j export, and an `eval_kg.py` scorer.
- Handling for problems found on real drawings:
  - the same tag on two items (`duplicate_tag`);
  - tags reused across sheets (`tag_reused`);
  - off-page flags naming the wrong drawing (`off_page_reference_mismatch`);
  - revision suffixes on drawing numbers;
  - two revisions of one drawing in one PDF (`possible_duplicate_revision`);
  - mounted equipment (`part_of`);
  - area instruments (`area` boundaries);
  - untagged gauges (`function`);
  - valve-type codes kept out of loops;
  - P&ID detail preferred over PFD shortcuts.
- Tested on three real plants: two vector drawing sets with outlined text and one scanned set.
