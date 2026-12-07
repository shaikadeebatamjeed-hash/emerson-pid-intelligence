"""Evidence-grounded query and troubleshooting engine over pidkg Graph & DuckDB."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from pidkg.isa import normalize_tag
from pidkg.loops import sensed_points
from pidkg.store import Graph


@dataclass
class Citation:
    node_id: str
    label: str
    node_type: str
    sheets: list[str]
    confidence: float
    status: str  # "verified_drawing" | "inferred" | "low_confidence"


@dataclass
class QueryAnswer:
    question: str
    summary: str
    facts: list[str] = field(default_factory=list)
    uncertainties: list[str] = field(default_factory=list)
    citations: list[Citation] = field(default_factory=list)


def load_graph(kg_dir: Path, include_pfd: bool = False) -> Graph:
    return Graph.load(kg_dir / "graph.json", include_pfd=include_pfd)


def _cite(g: Graph, nid: str, inferred: bool = False) -> Citation:
    n = g.nodes[nid]
    if inferred:
        status = "inferred"
    elif n.confidence < 0.7:
        status = "low_confidence"
    else:
        status = "verified_drawing"
    return Citation(
        node_id=n.id,
        label=n.label,
        node_type=n.type,
        sheets=list(n.sheets),
        confidence=n.confidence,
        status=status,
    )


def _match_nodes(g: Graph, question: str) -> list[str]:
    """Find graph node IDs mentioned in the natural-language question."""
    q_upper = question.upper()
    hits: list[str] = []

    # 1. Exact/normalized tag or ID tokens
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9,._-]*", question)
    for tok in tokens:
        nid = g.find(tok)
        if nid and nid not in hits:
            hits.append(nid)

    # 2. Multi-word tags or tags with spaces/commas/separators
    for n in g.kg.nodes:
        if n.type in ("Plant", "Sheet", "PipeSegment"):
            continue
        candidates = [c for c in (n.tag, n.label, n.name) if c]
        for c in candidates:
            cu = c.upper()
            if len(cu) >= 3 and cu in q_upper and n.id not in hits:
                hits.append(n.id)
                break
            nt = normalize_tag(c)
            if nt and len(nt) >= 3 and nt in q_upper and n.id not in hits:
                hits.append(n.id)
                break
    return hits


def answer_question(g: Graph, question: str) -> QueryAnswer:
    """Answer an engineering question deterministically from the knowledge graph."""
    q = question.strip()
    ql = q.lower()
    if not q:
        return QueryAnswer(question=q, summary="Please enter an engineering question.")

    matched = _match_nodes(g, q)
    facts: list[str] = []
    uncertainties: list[str] = []
    citations: list[Citation] = []
    seen_cites: set[str] = set()

    def add_cite(nid: str, inferred: bool = False) -> None:
        if nid not in seen_cites and nid in g.nodes:
            seen_cites.add(nid)
            citations.append(_cite(g, nid, inferred=inferred))

    if not matched:
        # Fallback: keyword search over equipment/instrument names
        words = [w for w in re.findall(r"[a-z0-9]{3,}", ql) if w not in {"what", "which", "where", "the", "and", "for", "with", "from", "into"}]
        for n in g.kg.nodes:
            if n.type in ("Plant", "Sheet", "PipeSegment"):
                continue
            hay = f"{n.label} {n.name or ''} {n.kind or ''}".lower()
            if any(w in hay for w in words):
                matched.append(n.id)
        matched = matched[:5]

    if not matched:
        sample_tags = [n.label for n in g.kg.nodes if n.type in ("Equipment", "Instrument")][:4]
        hint = f" (e.g., {', '.join(sample_tags)})" if sample_tags else ""
        return QueryAnswer(
            question=q,
            summary="No matching equipment, instrument, valve, or loop was found in the current knowledge graph.",
            uncertainties=[f"Try referencing a tag from this plant{hint} or an equipment name."],
        )

    want_up = any(k in ql for k in ("upstream", "feed", "feeds", "source", "before", "supply", "supplies"))
    want_down = any(k in ql for k in ("downstream", "after", "goes to", "destination", "outlet", "discharge"))
    want_inst = any(k in ql for k in ("instrument", "sensor", "measure", "transmitter", "alarm", "switch", "gauge", "trend"))
    want_loop = any(k in ql for k in ("loop", "control", "cascade", "interlock", "trip", "actuate"))

    for nid in matched[:3]:
        n = g.nodes[nid]
        add_cite(nid)
        facts.append(
            f"**{n.label}** (`{n.type}`{f', {n.kind}' if n.kind else ''}"
            f"{f' — {n.name}' if n.name and n.name != n.label else ''}) "
            f"on {', '.join(n.sheets) or 'unknown sheet'} (confidence {n.confidence:.2f})."
        )

        if want_up or (not want_down and not want_inst and not want_loop):
            ups = [
                (h, d) for h, d in g.walk(nid, "up")
                if g.nodes[h].type in ("Equipment", "Boundary")
            ]
            if ups:
                labels = [f"{g.nodes[h].label} ({d} hops)" for h, d in ups[:8]]
                facts.append(f"Upstream of **{n.label}**: {', '.join(labels)}.")
                for h, _ in ups[:8]:
                    add_cite(h)

        if want_down or (not want_up and not want_inst and not want_loop):
            downs = [
                (h, d) for h, d in g.walk(nid, "down")
                if g.nodes[h].type in ("Equipment", "Boundary")
            ]
            if downs:
                labels = [f"{g.nodes[h].label} ({d} hops)" for h, d in downs[:8]]
                facts.append(f"Downstream of **{n.label}**: {', '.join(labels)}.")
                for h, _ in downs[:8]:
                    add_cite(h)

        if want_inst or n.type in ("Equipment", "PipeSegment"):
            meas_in = [e.source for e in g.inn[nid] if e.type == "MEASURES"]
            if meas_in:
                inst_desc = []
                for iid in meas_in:
                    ins = g.nodes[iid]
                    add_cite(iid)
                    pts = sensed_points(iid, g.nodes, g.kg.edges)
                    inst_desc.append(f"{ins.label} ({ins.attributes.get('location', 'unknown')}, senses {', '.join(pts)})")
                facts.append(f"Instruments measuring **{n.label}**: {'; '.join(inst_desc)}.")

        if want_loop or n.type in ("Instrument", "ControlLoop"):
            loops = [e.target for e in g.out[nid] if e.type == "MEMBER_OF"]
            for lid in loops:
                ln = g.nodes[lid]
                add_cite(lid, inferred=True)
                facts.append(f"Control loop **{ln.label}**: {ln.attributes.get('description', ln.kind)}")
            sigs_out = [e for e in g.out[nid] if e.type == "SIGNAL_TO"]
            sigs_in = [e for e in g.inn[nid] if e.type == "SIGNAL_TO"]
            if sigs_out:
                facts.append(
                    f"Signals from **{n.label}**: "
                    + ", ".join(f"{g.nodes[e.target].label} ({e.attributes.get('purpose', 'unknown')})" for e in sigs_out)
                )
            if sigs_in:
                facts.append(
                    f"Signals into **{n.label}**: "
                    + ", ".join(f"{g.nodes[e.source].label} ({e.attributes.get('purpose', 'unknown')})" for e in sigs_in)
                )

        # Check inferred flow edges touching this node
        inferred_edges = [
            e for e in g.out[nid] + g.inn[nid]
            if e.type == "FLOWS_TO" and e.attributes.get("flow_direction") == "inferred"
        ]
        if inferred_edges:
            uncertainties.append(
                f"{len(inferred_edges)} flow edge(s) connected to {n.label} have inferred (not drawn) flow direction."
            )

    if len(matched) >= 2:
        p = g.path(matched[0], matched[1]) or g.path(matched[1], matched[0])
        if p:
            facts.append(
                f"Directed flow path between **{g.nodes[p[0]].label}** and **{g.nodes[p[-1]].label}**: "
                + " -> ".join(g.nodes[x].label for x in p)
            )
            for x in p:
                add_cite(x)

    if g.kg.issues:
        related_issues = [
            i for i in g.kg.issues
            if i.get("node") in matched and i.get("severity") in ("error", "warning")
        ]
        for i in related_issues:
            uncertainties.append(f"QA {i['severity']} ({i['code']}): {i['message']}")

    summary = (
        f"Retrieved {len(facts)} evidence-backed finding(s) across "
        f"{len({s for c in citations for s in c.sheets})} drawing sheet(s)."
    )
    return QueryAnswer(
        question=q,
        summary=summary,
        facts=facts,
        uncertainties=uncertainties,
        citations=citations,
    )
