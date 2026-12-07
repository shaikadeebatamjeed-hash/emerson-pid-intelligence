"""Workspace discovery and deterministic pipeline execution wrappers."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import PIDKG_SCRIPTS_DIR, ROOT_DIR


@dataclass
class WorkspaceInfo:
    name: str
    path: Path
    has_manifest: bool
    has_pages: bool
    has_extract: bool
    has_kg: bool


def list_workspaces(base_dir: Optional[Path] = None) -> list[WorkspaceInfo]:
    """Return available plant workspaces under ``work/`` (plus synthetic mini_plant if built)."""
    work_root = base_dir or (ROOT_DIR / "work")
    items: list[WorkspaceInfo] = []
    if work_root.exists():
        for p in sorted(work_root.iterdir()):
            if not p.is_dir():
                continue
            items.append(
                WorkspaceInfo(
                    name=p.name,
                    path=p,
                    has_manifest=(p / "manifest.json").exists(),
                    has_pages=(p / "pages").exists(),
                    has_extract=bool(list((p / "extract").glob("page_*.json")))
                    if (p / "extract").exists()
                    else False,
                    has_kg=(p / "kg" / "graph.json").exists(),
                )
            )
    return items


def run_script(script_name: str, args: list[str]) -> tuple[int, str]:
    """Execute an existing pid-to-kg script and return (exit_code, combined_output)."""
    script_path = PIDKG_SCRIPTS_DIR / script_name
    cmd = [sys.executable, str(script_path), *args]
    proc = subprocess.run(
        cmd,
        cwd=str(ROOT_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    out = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    return proc.returncode, out.strip()


def load_manifest(work_dir: Path) -> dict:
    path = work_dir / "manifest.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))
