"""Automated tests for the Emerson P&ID Intelligence prototype layer."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from emerson_pid.extractor import _clamp_bbox, auto_extract_workspace  # noqa: E402
from emerson_pid.qa_reviews import issue_key, load_reviews, save_review  # noqa: E402
from emerson_pid.query_engine import answer_question  # noqa: E402
from emerson_pid.workspace import list_workspaces  # noqa: E402


def test_query_engine_answers_upstream_and_instruments(mini_graph):
    ans = answer_question(mini_graph, "What is upstream of P-101 and what instruments measure TK-100?")
    assert ans.facts
    joined = "\n".join(ans.facts)
    assert "TK-100" in joined
    assert "LT-200" in joined
    assert ans.citations


def test_query_engine_reports_missing_tag_cleanly(mini_graph):
    ans = answer_question(mini_graph, "What is connected to NONEXISTENT-999?")
    assert not ans.facts
    assert ans.uncertainties


def test_qa_review_persistence(tmp_path):
    issue = {"code": "equipment_not_connected", "page": 23, "node": "VCP-600,201", "sheet": "SHEET:P-601"}
    k = issue_key(issue)
    save_review(tmp_path, k, "verified", note="Electrical panel only")
    loaded = load_reviews(tmp_path)
    assert loaded[k]["status"] == "verified"
    assert loaded[k]["note"] == "Electrical panel only"


def test_list_workspaces_handles_empty_dir(tmp_path):
    assert list_workspaces(tmp_path) == []
    (tmp_path / "demo").mkdir()
    res = list_workspaces(tmp_path)
    assert len(res) == 1
    assert res[0].name == "demo"
    assert not res[0].has_kg


def test_auto_extract_from_hints_handles_negative_bbox(tmp_path):
    assert _clamp_bbox([0.1, -0.49, 0.2, -0.48]) == [0.1, 0.0, 0.2, 0.0]

    (tmp_path / "hints").mkdir()
    (tmp_path / "pages" / "page_01").mkdir(parents=True)
    (tmp_path / "manifest.json").write_text(
        json.dumps({"selected_pages": [1], "pages": [{"page": 1, "page_class": "vector_text"}]}),
        encoding="utf-8",
    )
    (tmp_path / "hints" / "page_01.json").write_text(
        json.dumps(
            {
                "page": 1,
                "runs": [{"text": "P-100"}],
                "tag_candidates": [
                    {"text": "TK-101", "bbox": [0.1, -0.2, 0.2, 0.3], "conf": 1.0, "isa": False, "equipment_like": True},
                    {"text": "FIT-101", "bbox": [0.3, 0.4, 0.35, 0.45], "conf": 1.0, "isa": True, "equipment_like": False},
                ],
            }
        ),
        encoding="utf-8",
    )
    written = auto_extract_workspace(tmp_path)
    assert len(written) == 1
    data = json.loads(written[0].read_text(encoding="utf-8"))
    assert data["equipment"][0]["tag"] == "TK-101"
    assert data["equipment"][0]["bbox"] == [0.1, 0.0, 0.2, 0.3]
    assert data["instruments"][0]["tag"] == "FIT-101"

