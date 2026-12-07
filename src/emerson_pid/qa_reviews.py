"""Persistent engineering QA review status (verified / rejected / pending)."""

from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path
from typing import Literal

ReviewStatus = Literal["pending", "verified", "rejected"]


def issue_key(issue: dict) -> str:
    """Stable identifier for a QA issue across rebuilds."""
    return "|".join(
        [
            str(issue.get("code", "")),
            str(issue.get("page", "")),
            str(issue.get("node", "")),
            str(issue.get("sheet", "")),
        ]
    )


def load_reviews(kg_dir: Path) -> dict[str, dict]:
    path = kg_dir / "qa_reviews.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_review(
    kg_dir: Path,
    key: str,
    status: ReviewStatus,
    note: str = "",
    reviewer: str = "Engineer",
) -> dict[str, dict]:
    reviews = load_reviews(kg_dir)
    reviews[key] = {
        "status": status,
        "note": note,
        "reviewer": reviewer,
        "updated_at": _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat(),
    }
    kg_dir.mkdir(parents=True, exist_ok=True)
    (kg_dir / "qa_reviews.json").write_text(json.dumps(reviews, indent=2), encoding="utf-8")
    return reviews
