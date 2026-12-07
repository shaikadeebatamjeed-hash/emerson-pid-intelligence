"""Emerson P&ID Intelligence — Industrial Engineering SaaS Platform."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import duckdb
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent
load_dotenv(ROOT_DIR / ".env")
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from emerson_pid.dxf_exporter import export_kg_to_dxf_bytes  # noqa: E402
from emerson_pid.extractor import auto_extract_workspace  # noqa: E402
from emerson_pid.graph_viz import build_interactive_graph_html  # noqa: E402
from emerson_pid.interactive_pid import build_interactive_pid_html  # noqa: E402
from emerson_pid.qa_reviews import issue_key, load_reviews, save_review  # noqa: E402
from emerson_pid.query_engine import answer_question, load_graph  # noqa: E402
from emerson_pid.studio_helpers import (  # noqa: E402
    export_kg_to_graphml_bytes,
    find_nearest_instruments_and_valves,
    save_studio_graph,
)
from emerson_pid.workspace import list_workspaces, run_script  # noqa: E402

st.set_page_config(
    page_title="Emerson P&ID Intelligence",
    page_icon="E",
    layout="wide",
    initial_sidebar_state="expanded",
)

NAV_SECTIONS = [
    "Home",
    "Projects",
    "P&ID Studio",
    "Knowledge Graph",
    "Equipment & Instrumentation",
    "AI Assistant",
    "Warnings & Errors",
]


def _inject_css() -> None:
    st.markdown(
        """
        <style>
        .stApp { background-color: #0B1120; color: #F8FAFC; }
        section[data-testid="stSidebar"] {
            background-color: #0F172A;
            border-right: 1px solid #1E293B;
        }
        .saas-hero {
            background: linear-gradient(135deg, #0F172A 0%, #111827 100%);
            border: 1px solid #1E293B;
            border-left: 4px solid #14B8A6;
            border-radius: 10px;
            padding: 1.25rem 1.5rem;
            margin-bottom: 1rem;
        }
        .saas-hero h1 { margin: 0; font-size: 1.5rem; color: #F8FAFC; font-weight: 700; }
        .saas-hero p { margin: 0.3rem 0 0 0; color: #94A3B8; font-size: 0.9rem; }
        .metric-card {
            background-color: #111827; border: 1px solid #1E293B;
            border-radius: 8px; padding: 0.9rem 1rem;
        }
        .metric-label { color: #94A3B8; font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.05em; }
        .metric-value { color: #F8FAFC; font-size: 1.5rem; font-weight: 700; margin-top: 0.15rem; }
        .metric-sub { color: #14B8A6; font-size: 0.75rem; margin-top: 0.1rem; }
        .prop-panel {
            background-color: #0F172A; border: 1px solid #1E293B;
            border-radius: 8px; padding: 0.9rem 1rem; margin-bottom: 0.8rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _render_top_nav() -> str:
    """Single persistent top navigation bar."""
    cols = st.columns(len(NAV_SECTIONS))
    active = st.session_state["nav_section"]
    for col, sec in zip(cols, NAV_SECTIONS):
        if col.button(
            sec,
            key=f"topnav_{sec}",
            type="primary" if active == sec else "secondary",
            use_container_width=True,
        ):
            st.session_state["nav_section"] = sec
            st.rerun()
    st.divider()
    return st.session_state["nav_section"]


def main() -> None:
    _inject_css()

    if "nav_section" not in st.session_state:
        st.session_state["nav_section"] = "Home"
    if "ai_history" not in st.session_state:
        st.session_state["ai_history"] = []

    workspaces = list_workspaces()
    ws_names = [w.name for w in workspaces]

    # Persistent Top Navigation
    active_section = _render_top_nav()

    # Resolve Active Plant
    active_ws = None
    if ws_names:
        saved = st.session_state.get("active_ws_name")
        if saved not in ws_names:
            built = [w.name for w in workspaces if w.has_kg]
            st.session_state["active_ws_name"] = built[0] if built else ws_names[0]
        active_ws = next((w for w in workspaces if w.name == st.session_state["active_ws_name"]), None)

    graph = load_graph(active_ws.path / "kg") if active_ws and active_ws.has_kg else None

    # ------------------------------------------------------------------
    # DYNAMIC CONTEXTUAL LEFT SIDEBAR (Changes per active section)
    # ------------------------------------------------------------------
    with st.sidebar:
        st.markdown("### Emerson P&ID")
        st.caption(f"Workspace: **{active_section}**")
        if ws_names:
            sel_ws = st.selectbox(
                "Active Plant",
                ws_names,
                index=ws_names.index(st.session_state["active_ws_name"]),
                key="sb_active_plant",
            )
            if sel_ws != st.session_state["active_ws_name"]:
                st.session_state["active_ws_name"] = sel_ws
                st.rerun()
        st.divider()

        # Section-specific sidebar controls
        if active_section == "Home":
            st.markdown("**System Status**")
            st.caption(f"Projects loaded: {len(workspaces)}")
            if graph:
                sev = graph.kg.stats.get("issues_by_severity", {})
                st.caption(f"Active KG: Ready ({sev.get('warning', 0)} warnings, {sev.get('error', 0)} errors)")
            else:
                st.caption("Active KG: Not built")
            st.markdown("**Quick Actions**")
            if st.button("Open P&ID Studio", key="sb_home_studio", use_container_width=True):
                st.session_state["nav_section"] = "P&ID Studio"
                st.rerun()
            if st.button("Upload New P&ID", key="sb_home_upload", use_container_width=True):
                st.session_state["nav_section"] = "Projects"
                st.rerun()

        elif active_section == "Projects":
            st.markdown("**Project Actions**")
            if active_ws and graph:
                dxf_bytes = export_kg_to_dxf_bytes(graph.kg, page_no=1)
                st.download_button(
                    "Export Plant DXF (.dxf)",
                    data=dxf_bytes,
                    file_name=f"{active_ws.name}_pid.dxf",
                    mime="application/dxf",
                    use_container_width=True,
                )
            if active_ws:
                st.markdown("**Recent Source PDFs**")
                pdfs = sorted((active_ws.path / "source").glob("*.pdf")) if (active_ws.path / "source").exists() else []
                for p in pdfs[:5]:
                    st.caption(f"`{p.name}`")

        elif active_section == "P&ID Studio":
            st.markdown("**Sheet & Layers**")
            page_dirs = sorted((active_ws.path / "pages").glob("page_*")) if active_ws and active_ws.has_pages else []
            max_p = max(1, len(page_dirs))
            studio_page = st.number_input("Sheet / Page", min_value=1, max_value=max_p, value=1, step=1, key="studio_page")
            studio_tag_search = st.text_input("Locate Tag", placeholder="e.g. P-101, PT-102", key="studio_tag_search")
            show_ref = st.checkbox("Reference PDF Layer", value=True, key="studio_show_ref")
            show_edges = st.checkbox("Piping & Signal Lines", value=True, key="studio_show_edges")
            layer_types = set(
                st.multiselect(
                    "Visible Layers",
                    ["Equipment", "Instrument", "Component", "OffPageConnector", "Boundary"],
                    default=["Equipment", "Instrument", "Component", "OffPageConnector"],
                    key="studio_layers",
                )
            )
            st.divider()
            st.markdown("**Component Inspector**")
            if graph:
                editable = [n for n in graph.kg.nodes if n.type not in ("Plant", "Sheet", "PipeSegment")]
                node_map = {f"{n.label} ({n.type})": n.id for n in sorted(editable, key=lambda x: x.label)}
                sel_lbl = st.selectbox("Select Component", ["(None)"] + list(node_map.keys()), key="studio_sel_comp")
            else:
                node_map = {}
                sel_lbl = "(None)"

        elif active_section == "Knowledge Graph":
            st.markdown("**Graph Filters**")
            if graph:
                all_nt = sorted({n.type for n in graph.kg.nodes if n.type not in ("Plant", "Sheet")})
                all_et = sorted({e.type for e in graph.kg.edges})
                kg_search = st.text_input("Search Tag", placeholder="Filter by tag...", key="kg_search")
                vis_nt = st.multiselect("Node Types", all_nt, default=[t for t in all_nt if t != "PipeSegment"], key="kg_nt")
                vis_et = st.multiselect("Relationships", all_et, default=all_et, key="kg_et")
                st.divider()
                st.markdown("**Export**")
                st.download_button(
                    "Export JSON",
                    data=json.dumps(graph.kg.model_dump(mode="json"), indent=2).encode("utf-8"),
                    file_name=f"{active_ws.name}_graph.json",
                    mime="application/json",
                    use_container_width=True,
                )
                st.download_button(
                    "Export GraphML",
                    data=export_kg_to_graphml_bytes(graph.kg),
                    file_name=f"{active_ws.name}_graph.graphml",
                    mime="application/graphml+xml",
                    use_container_width=True,
                )

        elif active_section == "Equipment & Instrumentation":
            st.markdown("**Component Filters**")
            eq_cat = st.multiselect("Categories", ["Equipment", "Instrument", "Component"], default=["Equipment", "Instrument"], key="eq_cat")
            eq_search = st.text_input("Tag Search", placeholder="e.g. TK-101", key="eq_search")

        elif active_section == "AI Assistant":
            st.markdown("**Context & History**")
            if graph:
                tags = ["Plant-Wide"] + sorted({n.label for n in graph.kg.nodes if n.type in ("Equipment", "Instrument")})
                ai_ctx = st.selectbox("Focus Component", tags, key="ai_ctx")
            else:
                ai_ctx = "Plant-Wide"
            if st.button("Clear Chat History", key="ai_clear", use_container_width=True):
                st.session_state["ai_history"] = []
                st.rerun()

        elif active_section == "Warnings & Errors":
            st.markdown("**QA Filters**")
            sev_filter = st.multiselect("Severity", ["error", "warning", "info"], default=["error", "warning"], key="qa_sev")
            status_filter = st.multiselect("Resolution Status", ["pending", "verified", "rejected"], default=["pending", "verified", "rejected"], key="qa_stat")

    # ------------------------------------------------------------------
    # MAIN WORKSPACE
    # ------------------------------------------------------------------
    if active_section == "Home":
        st.markdown(
            """
            <div class="saas-hero">
                <h1>Emerson P&ID Intelligence</h1>
                <p>Interactive P&ID digitization, CAD DXF export, knowledge graph reasoning, and engineering QA.</p>
            </div>
            """,
            unsafe_allow_html=True,
        )
        total_pdfs = sum(len(list((w.path / "source").glob("*.pdf"))) for w in workspaces if (w.path / "source").exists())
        eq_cnt = graph.kg.stats.get("nodes_by_type", {}).get("Equipment", 0) if graph else 0
        inst_cnt = graph.kg.stats.get("nodes_by_type", {}).get("Instrument", 0) if graph else 0
        node_cnt = len(graph.kg.nodes) if graph else 0
        edge_cnt = graph.kg.stats.get("edges", 0) if graph else 0

        m1, m2, m3, m4, m5 = st.columns(5)
        m1.markdown(f'<div class="metric-card"><div class="metric-label">Uploaded P&IDs</div><div class="metric-value">{total_pdfs}</div><div class="metric-sub">{len(workspaces)} projects</div></div>', unsafe_allow_html=True)
        m2.markdown(f'<div class="metric-card"><div class="metric-label">Equipment</div><div class="metric-value">{eq_cnt}</div><div class="metric-sub">Active plant</div></div>', unsafe_allow_html=True)
        m3.markdown(f'<div class="metric-card"><div class="metric-label">Instruments</div><div class="metric-value">{inst_cnt}</div><div class="metric-sub">ISA-5.1 tags</div></div>', unsafe_allow_html=True)
        m4.markdown(f'<div class="metric-card"><div class="metric-label">Graph Nodes</div><div class="metric-value">{node_cnt}</div><div class="metric-sub">Entities</div></div>', unsafe_allow_html=True)
        m5.markdown(f'<div class="metric-card"><div class="metric-label">Connections</div><div class="metric-value">{edge_cnt}</div><div class="metric-sub">Piping & signals</div></div>', unsafe_allow_html=True)

        st.markdown("#### Recent Projects & Processing Status")
        if workspaces:
            rows = [
                {
                    "Project": w.name,
                    "Manifest": "Ready" if w.has_manifest else "Missing",
                    "Pages": "Ready" if w.has_pages else "Missing",
                    "Extracted": "Ready" if w.has_extract else "Missing",
                    "Knowledge Graph": "Ready" if w.has_kg else "Missing",
                }
                for w in workspaces
            ]
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    elif active_section == "Projects":
        st.subheader("Projects & P&ID Ingestion")
        with st.form("upload_form"):
            plant_name = st.text_input("Plant / Project Name", value="New Plant")
            pages_spec = st.text_input("Pages to Process (e.g. `1-3` or leave blank for all)", value="")
            uploaded_pdf = st.file_uploader("Upload P&ID PDF", type=["pdf"])
            submitted = st.form_submit_button("Probe, Render & Build Knowledge Graph")

        if submitted:
            if not uploaded_pdf:
                st.error("Please upload a PDF file.")
            else:
                slug = re.sub(r"[^a-z0-9]+", "-", plant_name.lower()).strip("-") or "plant"
                ws_dir = ROOT_DIR / "work" / slug
                (ws_dir / "source").mkdir(parents=True, exist_ok=True)
                pdf_path = ws_dir / "source" / uploaded_pdf.name
                pdf_path.write_bytes(uploaded_pdf.getbuffer())

                probe_args = [str(pdf_path), "--work", str(ws_dir), "--plant-name", plant_name]
                if pages_spec.strip():
                    probe_args.extend(["--pages", pages_spec.strip()])
                with st.spinner("Running probe_pdf.py..."):
                    rc1, out1 = run_script("probe_pdf.py", probe_args)
                st.code(out1, language="text")

                if rc1 == 0:
                    render_args = [str(ws_dir)]
                    if pages_spec.strip():
                        render_args.extend(["--pages", pages_spec.strip()])
                    with st.spinner("Running render_pages.py..."):
                        rc2, out2 = run_script("render_pages.py", render_args)
                    st.code(out2, language="text")
                    if rc2 == 0:
                        with st.spinner("Running make_hints.py..."):
                            rc3, out3 = run_script("make_hints.py", render_args)
                        st.code(out3, language="text")
                        if rc3 == 0:
                            with st.spinner("Generating PageExtraction JSONs..."):
                                extracted = auto_extract_workspace(ws_dir)
                            st.write(f"Generated {len(extracted)} extraction file(s).")
                            with st.spinner("Running build_kg.py..."):
                                rc4, out4 = run_script("build_kg.py", [str(ws_dir)])
                            st.code(out4, language="text")
                            st.session_state["active_ws_name"] = slug
                            if rc4 == 0:
                                st.success(f"Workspace `work/{slug}` processed end-to-end.")
                            else:
                                st.warning(f"Workspace `work/{slug}` built with QA issues. Check Warnings & Errors.")

    elif active_section == "P&ID Studio":
        if not active_ws or not graph:
            st.info("Select or build a project first to open P&ID Studio.")
        else:
            sel_node = graph.nodes[node_map[sel_lbl]] if sel_lbl != "(None)" and sel_lbl in node_map else None
            if sel_node:
                main_col, prop_col = st.columns([3.0, 1.1], gap="medium")
            else:
                main_col = st.container()
                prop_col = None

            with main_col:
                pdir = active_ws.path / "pages" / f"page_{int(studio_page):02d}"
                img_path = pdir / "overview.png" if (pdir / "overview.png").exists() else (pdir / "page.png")
                html_pid = build_interactive_pid_html(
                    graph.kg,
                    page_no=int(studio_page),
                    img_path=img_path if img_path.exists() else None,
                    visible_types=layer_types,
                    show_edges=show_edges,
                    show_reference=show_ref,
                    highlight_tag=studio_tag_search.strip(),
                    height_px=640,
                )
                components.html(html_pid, height=650, scrolling=False)

                with st.expander("Studio Editing Tools (Add / Connect / Modify Components)"):
                    ed1, ed2, ed3 = st.columns(3)
                    with ed1:
                        with st.form("studio_add"):
                            ntag = st.text_input("Tag", placeholder="e.g. P-102")
                            ntype = st.selectbox("Type", ["Equipment", "Instrument", "Component", "OffPageConnector", "Boundary"])
                            nkind = st.text_input("Kind", placeholder="e.g. pump")
                            nxp = st.slider("X", 0.05, 0.95, 0.5, 0.05)
                            nyp = st.slider("Y", 0.05, 0.95, 0.5, 0.05)
                            if st.form_submit_button("Add Component") and ntag.strip():
                                from pidkg.models import Node, Provenance
                                nid = f"{ntype.lower()}:{ntag.strip()}"
                                if nid not in graph.nodes:
                                    graph.kg.nodes.append(
                                        Node(
                                            id=nid, type=ntype, label=ntag.strip(), kind=nkind.strip() or None,
                                            confidence=1.0, sheets=[f"Sheet {int(studio_page)}"],
                                            provenance=[Provenance(page=int(studio_page), bbox=[nxp - 0.03, nyp - 0.03, nxp + 0.03, nyp + 0.03])],
                                        )
                                    )
                                    save_studio_graph(active_ws.path / "kg", graph.kg)
                                    st.rerun()
                    with ed2:
                        if len(node_map) >= 2:
                            with st.form("studio_conn"):
                                s_l = st.selectbox("From", list(node_map.keys()), key="st_s")
                                t_l = st.selectbox("To", list(node_map.keys()), key="st_t")
                                r_t = st.selectbox("Relation", ["flows_to", "measures", "controls", "signal_to", "connected_to"])
                                if st.form_submit_button("Connect"):
                                    from pidkg.models import Edge
                                    if node_map[s_l] != node_map[t_l]:
                                        graph.kg.edges.append(Edge(source=node_map[s_l], target=node_map[t_l], type=r_t, confidence=1.0))
                                        save_studio_graph(active_ws.path / "kg", graph.kg)
                                        st.rerun()
                    with ed3:
                        if sel_node:
                            new_l = st.text_input("Rename Tag", value=sel_node.label)
                            if st.button("Update Tag"):
                                sel_node.label = new_l.strip() or sel_node.label
                                save_studio_graph(active_ws.path / "kg", graph.kg)
                                st.rerun()
                            if st.button("Delete Tag"):
                                graph.kg.nodes = [n for n in graph.kg.nodes if n.id != sel_node.id]
                                graph.kg.edges = [e for e in graph.kg.edges if e.source != sel_node.id and e.target != sel_node.id]
                                save_studio_graph(active_ws.path / "kg", graph.kg)
                                st.rerun()

            if prop_col is not None and sel_node is not None:
                with prop_col:
                    st.markdown('<div class="prop-panel">', unsafe_allow_html=True)
                    st.markdown(f"#### {sel_node.label}")
                    st.caption(f"Type: **{sel_node.type}** | Kind: **{sel_node.kind or '-'}**")
                    st.caption(f"Confidence: **{sel_node.confidence:.2f}**")
                    if st.button("View in Knowledge Graph", key="goto_kg_btn", use_container_width=True):
                        st.session_state["kg_selected_node"] = sel_node.id
                        st.session_state["nav_section"] = "Knowledge Graph"
                        st.rerun()
                    if sel_node.type == "Equipment":
                        st.markdown("**Nearest Instruments & Valves**")
                        nearest = find_nearest_instruments_and_valves(graph, sel_node.id, max_results=6)
                        if nearest:
                            st.dataframe(pd.DataFrame(nearest)[["Tag", "Type", "Graph Hops"]], use_container_width=True, hide_index=True)
                    st.markdown("</div>", unsafe_allow_html=True)

    elif active_section == "Knowledge Graph":
        if not graph:
            st.info("Build a knowledge graph first to explore nodes and edges.")
        else:
            html_graph = build_interactive_graph_html(
                graph.kg,
                include_types=vis_nt,
                include_edge_types=vis_et,
                height_px=580,
            )
            components.html(html_graph, height=595, scrolling=False)

            st.divider()
            all_nodes = [
                n for n in graph.kg.nodes
                if n.type not in ("Plant", "Sheet")
                and (not kg_search.strip() or kg_search.strip().lower() in n.label.lower())
            ]
            all_nodes.sort(key=lambda n: (n.type, n.label))
            opts = {f"{n.label} ({n.type}) [{n.id}]": n.id for n in all_nodes}
            if opts:
                default_k = next((k for k, v in opts.items() if v == st.session_state.get("kg_selected_node")), list(opts.keys())[0])
                sel_k = st.selectbox("Inspect Node", list(opts.keys()), index=list(opts.keys()).index(default_k))
                nid = opts[sel_k]
                node = graph.nodes[nid]

                c1, c2, c3, c4 = st.columns(4)
                c1.metric("Type", node.type)
                c2.metric("Kind", node.kind or "-")
                c3.metric("Confidence", f"{node.confidence:.2f}")
                c4.metric("Sheets", ", ".join(node.sheets) or "-")

                u_col, d_col = st.columns(2)
                with u_col:
                    st.markdown("**Upstream Equipment**")
                    ups = [{"Label": graph.nodes[h].label, "Type": graph.nodes[h].type, "Hops": d} for h, d in graph.walk(nid, "up") if graph.nodes[h].type in ("Equipment", "Boundary")]
                    st.dataframe(pd.DataFrame(ups), use_container_width=True, hide_index=True)
                with d_col:
                    st.markdown("**Downstream Equipment**")
                    downs = [{"Label": graph.nodes[h].label, "Type": graph.nodes[h].type, "Hops": d} for h, d in graph.walk(nid, "down") if graph.nodes[h].type in ("Equipment", "Boundary")]
                    st.dataframe(pd.DataFrame(downs), use_container_width=True, hide_index=True)

                if node.type == "Equipment":
                    st.markdown("**Nearest Instruments & Valves**")
                    nearest = find_nearest_instruments_and_valves(graph, nid, max_results=10)
                    if nearest:
                        st.dataframe(pd.DataFrame(nearest), use_container_width=True, hide_index=True)

    elif active_section == "Equipment & Instrumentation":
        if not graph:
            st.info("Load a built knowledge graph first.")
        else:
            st.subheader(f"Equipment & Instrumentation — {graph.kg.plant.name}")
            rows = [
                {
                    "Tag": n.label,
                    "Category": n.type,
                    "Kind": n.kind or "-",
                    "Sheets": ", ".join(n.sheets),
                    "Confidence": round(n.confidence, 2),
                }
                for n in graph.kg.nodes
                if n.type in eq_cat and (not eq_search.strip() or eq_search.strip().lower() in n.label.lower())
            ]
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

            db_path = active_ws.path / "kg" / "graph.duckdb"
            if db_path.exists():
                st.markdown("#### Equipment-to-Equipment Flow")
                con = duckdb.connect(str(db_path), read_only=True)
                try:
                    df_flow = con.sql('SELECT from_label AS "From", to_label AS "To", via_lines AS "Lines" FROM equipment_flow ORDER BY from_label').df()
                    st.dataframe(df_flow, use_container_width=True, hide_index=True)
                finally:
                    con.close()

    elif active_section == "AI Assistant":
        if not graph:
            st.info("Load a built knowledge graph to use the AI Assistant.")
        else:
            st.subheader(f"AI Engineering Assistant — {graph.kg.plant.name}")
            if ai_ctx != "Plant-Wide":
                st.caption(f"Focused on: **{ai_ctx}**")
            q = st.text_input("Ask an engineering question", placeholder="e.g. What instruments and valves are connected to P-101?")
            if st.button("Ask", type="primary") and q.strip():
                ans = answer_question(graph, q.strip())
                st.session_state["ai_history"].insert(0, {"q": q.strip(), "ans": ans})

            for item in st.session_state["ai_history"]:
                st.markdown(f"**Q:** {item['q']}")
                ans = item["ans"]
                st.markdown(ans.summary)
                for f in ans.facts:
                    st.markdown(f"- {f}")
                if ans.uncertainties:
                    st.warning("\n".join(ans.uncertainties))
                st.divider()

    elif active_section == "Warnings & Errors":
        if not active_ws or not graph:
            st.info("No QA data available yet.")
        else:
            st.subheader("Warnings & Errors — Engineering QA")
            kg_dir = active_ws.path / "kg"
            reviews = load_reviews(kg_dir)
            shown = [
                i for i in graph.kg.issues
                if i.get("severity") in sev_filter
                and reviews.get(issue_key(i), {}).get("status", "pending") in status_filter
            ]
            st.write(f"Showing **{len(shown)}** of {len(graph.kg.issues)} total QA items.")
            for idx, issue in enumerate(shown[:50]):
                k = issue_key(issue)
                status = reviews.get(k, {}).get("status", "pending")
                badge = {"verified": "Verified", "rejected": "Rejected", "pending": "Pending"}[status]
                with st.expander(f"[{issue['severity'].upper()}] {issue['code']} — {issue.get('node', issue.get('sheet', ''))} ({badge})"):
                    st.write(issue["message"])
                    st.caption(f"Page: {issue.get('page', '-')} | Sheet: {issue.get('sheet', '-')}")
                    b1, b2, _ = st.columns([1, 1, 3])
                    if b1.button("Mark Verified", key=f"ver_{idx}_{k}"):
                        save_review(kg_dir, k, "verified")
                        st.rerun()
                    if b2.button("Mark Rejected", key=f"rej_{idx}_{k}"):
                        save_review(kg_dir, k, "rejected")
                        st.rerun()


if __name__ == "__main__":
    main()
