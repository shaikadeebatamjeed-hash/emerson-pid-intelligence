# Emerson P&ID Intelligence — Project Report

## 1. Abstract
Emerson P&ID Intelligence (`pid-to-kg`) is a Python-based engineering platform developed independently using **Antigravity** as the development environment and AI-assisted coding tool. It converts Piping & Instrumentation Diagrams (P&IDs) from `.dxf` and searchable `.pdf` formats into structured, queryable Process Knowledge Graphs. The system combines automated CAD/PDF entity extraction, ISA-5.1 control-loop assembly, DuckDB persistence, QA verification, and a multi-user web studio with Light/Dark theming.

---

## 2. Introduction
In process industries, P&IDs define the functional relationship between vessels, pumps, valves, piping, and instrumentation. Extracting this connectivity manually for HAZOP studies, LOTO isolation planning, or Management of Change (MOC) is time-consuming and error-prone. This project automates the conversion of engineering drawings into a connected graph that both engineers and LLM-assisted tools can query.

---

## 3. Problem Definition
- Engineering drawings in `.dxf` or `.pdf` formats are visual documents rather than structured data models.
- Searching for upstream/downstream equipment, verifying instrument loop completeness, or comparing two drawing revisions requires manual tracing.
- Multi-user engineering teams need isolated workspaces and secure authentication when accessing P&ID knowledge graphs.

---

## 4. Objectives
1. Parse `.dxf` and searchable `.pdf` P&IDs into a standardized `KnowledgeGraph` schema (`pidkg/models.py`).
2. Persist extracted graphs as `graph.json` and `graph.duckdb` for fast SQL and graph traversal queries.
3. Provide a web-based P&ID Knowledge Studio (`/studio`) with interactive visualization, AI-assisted querying, QA reporting, MOC Diff, and standard exports (CSV, DEXPI XML, GraphML, JSON).
4. Implement secure user authentication (`work/auth.db`) with isolated per-user workspaces (`work/users/user_<id>/`).

---

## 5. System Architecture
The application follows a lightweight client-server architecture:
- **Frontend:** Static HTML/CSS/JS served by `studio.py` (`/`, `/login`, `/signup`, `/studio`).
- **Backend:** `ThreadingHTTPServer` in `skills/pid-to-kg/scripts/studio.py` exposing REST endpoints (`/api/auth/*`, `/api/projects`, `/api/project`, `/api/upload-dxf`, `/api/query`, `/api/diff`, `/api/assistant`, `/api/export`, `/api/delete-project`).
- **Data Layer:**
  - `work/auth.db` (SQLite) for user credentials and session tokens.
  - `work/users/user_<id>/<project>/kg/` for per-user `graph.json`, `graph.duckdb`, `summary.md`, `qa_report.md`, and `audit_log.jsonl`.

---

## 6. Methodology & Implementation
1. **DXF Extraction (`pidkg/dxf.py`):** Reads CAD entities, blocks, and text to extract equipment, valves, instruments, and pipe segments with exact coordinates.
2. **PDF Extraction (`studio.py` & `pidkg/pdf.py`):** Extracts searchable text runs, clamps bounding boxes to `[0.0, 1.0]`, pairs multi-line ISA-5.1 instrument bubbles, identifies named equipment, and infers process/signal edges.
3. **Graph Assembly (`pidkg/build.py` & `pidkg/loops.py`):** Normalizes tags (`pidkg/isa.py`), constructs `Node` and `Edge` objects, and groups instruments into `ControlLoop`s.
4. **Authentication (`studio.py`):** Hashes passwords with `hashlib.pbkdf2_hmac("sha256", ..., 200_000)` and 16-byte random salts, issuing 7-day `HttpOnly` session cookies (`pidkg_session`).

---

## 7. Modules & Responsibilities
- `skills/pid-to-kg/scripts/studio.py`: HTTP server, authentication, per-user workspace routing, PDF extraction, and API handlers.
- `skills/pid-to-kg/scripts/pidkg/models.py`: Pydantic data models (`Equipment`, `Component`, `Instrument`, `Line`, `Signal`, `KnowledgeGraph`).
- `skills/pid-to-kg/scripts/pidkg/dxf.py` & `pdf.py`: DXF parser and PDF text-run extractor.
- `skills/pid-to-kg/scripts/pidkg/build.py` & `loops.py`: Graph builder and ISA-5.1 loop assembler.
- `skills/pid-to-kg/scripts/pidkg/store.py`, `qa.py`, `summary.py`: DuckDB writer, QA checker, and Markdown summary generator.
- `skills/pid-to-kg/scripts/studio/`: `home.html`, `index.html`, `login.html`, `signup.html`.

---

## 8. Technologies Used
Python 3.10+, `pypdfium2`, `pillow`, `pydantic`, `duckdb`, `networkx`, `lxml`, `sqlite3`, HTML5/CSS3/JavaScript/SVG, and `pytest`.

---

## 9. Results & Current Capabilities
- Converts `.dxf` drawings and searchable `.pdf` P&IDs into interactive Knowledge Graphs.
- Supports Light/Dark theming, buffering overlays during upload/export, read-only DuckDB SQL queries, MOC Diff, QA verification, and project deletion.
- Enforces user authentication and isolates project storage per user.

---

## 10. Limitations
- PDF extraction relies on searchable text layers; scanned or outlined-text (SHX) PDFs without OCR (`rapidocr-onnxruntime` is restricted to Python `< 3.13`) only extract searchable titleblock tags.
- Pipe connectivity for PDFs is inferred from equipment coordinates rather than traced from vector line primitives.

---

## 11. Future Scope
- Add OCR/vision extraction support for scanned and SHX-outlined PDFs.
- Implement vector path tracing for exact PDF pipe topology.
- Support cloud deployment with managed databases and object storage.

---

## 12. Conclusion
Emerson P&ID Intelligence successfully bridges static P&ID engineering drawings and interactive graph analytics, providing engineers with a secure, extensible workspace for process exploration, QA verification, and change management.
