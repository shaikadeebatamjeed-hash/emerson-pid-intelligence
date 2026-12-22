# Emerson P&ID Intelligence



---

`pid-to-kg` is a [Claude skill](https://code.claude.com/docs/en/skills) that reads piping and instrumentation diagrams (P&IDs) and PFDs from PDF and builds a knowledge graph of the process. The PDFs can be digital (exported from CAD) or scanned. The graph captures:

Process plants rely on Piping & Instrumentation Diagrams (P&IDs) as the authoritative record of equipment, piping, instrumentation, and control loops. However, P&IDs are typically stored as static `.dxf` CAD files or `.pdf` drawings, making it difficult to programmatically trace upstream/downstream process connectivity, audit ISA-5.1 instrumentation loops, or compare revisions during Management of Change (MOC).

**Emerson P&ID Intelligence** (`pid-to-kg`), developed independently in **Antigravity**, converts `.dxf` and searchable `.pdf` drawings into a structured, queryable Knowledge Graph backed by JSON, DuckDB, and an interactive web studio.

---

No programming is needed. You need [Claude Code](https://code.claude.com/docs/en/overview) (the desktop app or the terminal version) and [Python](https://www.python.org/downloads/) 3.10 or newer. Python 3.12 is the best choice: on 3.13 and later the skill still works, but without the text-recognition (OCR) cross-check and automatic page orientation.

**1. Download the skill.** On this page, click the green **Code** button, then **Download ZIP**. Unzip the file.

**2. Install it.** In the unzipped folder, open `skills` and copy the `pid-to-kg` folder into your personal Claude skills folder:

| System | Skills folder |
|---|---|
| Windows | `C:\Users\<your user name>\.claude\skills\` |
| macOS | `/Users/<your user name>/.claude/skills/` |

If the `skills` folder doesn't exist yet, create it. The `.claude` folder is hidden by default: in Windows File Explorer use **View → Show → Hidden items**, and in macOS Finder press **Cmd + Shift + .** to show it.

---

No P&IDs at hand? My [public chemical manufacturing datasets](https://github.com/ScottDuncanAI/public-chemical-manufacturing-datasets#pids) repo lists public P&ID sets from real permitted facilities, with the page numbers where the drawings are. Both digital and scanned sets are included.

- **Backend:** Python 3.10+, `http.server` (`ThreadingHTTPServer`), `sqlite3`, `hashlib` (PBKDF2-SHA256)
- **PDF & CAD Processing:** `pypdfium2`, `pillow`, `pydantic`
- **Graph & Storage:** `duckdb`, `networkx`, `lxml`
- **Frontend:** Vanilla HTML5, CSS3 (CSS custom properties), JavaScript, SVG
- **Testing:** `pytest`

---

## Installation & Setup

```bash
# 1. Clone the repository
git clone https://github.com/shaikadeebatamjeed-hash/emerson-pid-intelligence.git
cd emerson-pid-intelligence-work

# 2. Install in editable mode with dev dependencies
pip install -e ".[dev]"
```

---

## How to Run the Application

```bash
python skills/pid-to-kg/scripts/studio.py --no-browser --port 8765
```

- **Homepage:** `http://localhost:8765/`
- **Sign In / Sign Up:** `http://localhost:8765/login` | `http://localhost:8765/signup`
- **P&ID Knowledge Studio:** `http://localhost:8765/studio`

Run the test suite:

```bash
pytest
```

---

## Usage Instructions

1. Open `http://localhost:8765/` and click **Sign In** or **Open Workspace** to create an account at `/signup`.
2. Once logged in, you are redirected to `/studio`.
3. Click **Load Sample DXF** to explore the built-in sample plant, or click **+ Import P&ID** to upload `.dxf`, `.pdf`, or `.json` drawings.
4. Click any node in the graph or **Tag & Asset Index** to inspect its properties, or switch tabs to **AI Assistant**, **Query**, **Summary**, or **QA Report**.
5. Use **Export** to download CSV, DEXPI XML, GraphML, or JSON, or **Delete** to remove a project.

---

## Project Structure

```text
emerson-pid-intelligence-work/
├── pyproject.toml                  # Package metadata & dependencies
├── README.md                       # Project documentation
├── PROJECT_REPORT.md               # Technical project report
├── docs/                           # Documentation assets
├── tests/                          # Pytest suite & DXF test fixtures
│   └── fixtures/dxf/               # Sample .dxf P&ID drawings
└── skills/pid-to-kg/
    ├── SKILL.md                    # Skill workflow instructions
    ├── references/                 # ISA-5.1, ontology, & JSON schemas
    └── scripts/
        ├── studio.py               # Local HTTP server, auth, & API
        ├── studio/
        │   ├── home.html           # Editorial homepage (/)
        │   ├── index.html          # P&ID Knowledge Studio (/studio)
        │   ├── login.html          # Sign-in page (/login)
        │   └── signup.html         # Registration page (/signup)
        └── pidkg/                  # Core KG extraction & storage library
```

---

## Screenshots

- *Homepage (`/`) — Editorial landing page with interactive KG & live plant previews:* `[Placeholder: docs/screenshots/home.png]`
- *P&ID Knowledge Studio (`/studio`) — Dark & Light theme graph workbench:* `[Placeholder: docs/screenshots/studio.png]`
- *Authentication (`/login`, `/signup`) — Sign-in and registration:* `[Placeholder: docs/screenshots/auth.png]`

---

## Future Improvements

- Full OCR/vision fallback for scanned or outlined-text (SHX) PDFs on Python 3.13+.
- Vector pipe-line tracing directly from PDF path primitives.
- Cloud deployment configuration (PostgreSQL/S3-backed storage and HTTPS reverse proxy).
