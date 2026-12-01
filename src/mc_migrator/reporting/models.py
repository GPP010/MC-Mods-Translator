from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional


def make_unified_diff(original: str, updated: str, rel_path: str) -> str:
    """Genera un unified diff limpio entre el contenido original y el actualizado."""
    if original == updated:
        return ""
    lines = difflib.unified_diff(
        original.splitlines(keepends=True),
        updated.splitlines(keepends=True),
        fromfile=f"a/{rel_path}",
        tofile=f"b/{rel_path}",
        n=3,
    )
    return "".join(lines)


@dataclass
class RuleHit:
    rule_id: str
    rule_type: str
    line: int
    summary: str


@dataclass
class FileChange:
    phase: str  # "phase1" | "phase2" | "resources"
    rel_path: str
    summary: List[str] = field(default_factory=list)
    diff: str = ""
    rules_applied: List[RuleHit] = field(default_factory=list)
    applied: bool = False


@dataclass
class ManualReviewItem:
    severity: str  # "error" | "warning" | "info"
    category: str
    rel_path: str
    line: Optional[int]
    rule_id: str
    reason: str
    suggestion: str = ""
    snippet: str = ""


@dataclass
class BuildError:
    category: str  # "javac" | "mixin" | "gradle" | "unknown"
    rel_path: Optional[str]
    line: Optional[int]
    column: Optional[int]
    message: str
    details: str = ""
    hint: str = ""


@dataclass
class BuildCheckResult:
    attempted: bool = False
    skipped_reason: Optional[str] = None
    succeeded: bool = False
    return_code: Optional[int] = None
    command: str = ""
    duration_seconds: float = 0.0
    errors: List[BuildError] = field(default_factory=list)
    raw_log_excerpt: str = ""


@dataclass
class MigrationReport:
    source_dir: Path
    working_dir: Path
    isolation_mode: str
    git_branch: Optional[str]
    dry_run: bool
    profile_id: str
    target_mc: str
    detected_loader: str
    detected_mappings: str
    target_loader: str = "fabric"
    mod_id: Optional[str] = None
    mod_name: Optional[str] = None
    started_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    phase1_changes: List[FileChange] = field(default_factory=list)
    phase2_changes: List[FileChange] = field(default_factory=list)
    phase3_autofix_changes: List[FileChange] = field(default_factory=list)
    resource_changes: List[FileChange] = field(default_factory=list)
    manual_reviews: List[ManualReviewItem] = field(default_factory=list)
    build_check: BuildCheckResult = field(default_factory=BuildCheckResult)
    coverage_percent: float = 100.0
    total_mc_imports: int = 0
    unmapped_imports: Dict[str, List[str]] = field(default_factory=dict)
    stats: Dict[str, int] = field(default_factory=dict)

    @property
    def all_changes(self) -> List[FileChange]:
        return self.phase1_changes + self.phase2_changes + self.phase3_autofix_changes + self.resource_changes

    def count_by_severity(self) -> Dict[str, int]:
        counts = {"error": 0, "warning": 0, "info": 0}
        for item in self.manual_reviews:
            counts[item.severity] = counts.get(item.severity, 0) + 1
        return counts
