from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional

from mc_migrator.config import TargetProfile
from mc_migrator.platform_utils import to_posix_rel, write_utf8_text
from mc_migrator.reporting.models import FileChange, make_unified_diff


def update_gradle_wrapper(
    path: Path,
    root: Path,
    profile: TargetProfile,
    dry_run: bool = False,
) -> Optional[FileChange]:
    """Actualiza distributionUrl en gradle-wrapper.properties a la versión de Gradle objetivo."""
    original = path.read_text(encoding="utf-8")
    escaped_url = profile.gradle_distribution_url.replace("://", r"\://")
    summary: List[str] = []

    def _replace(match: re.Match) -> str:
        old_url = match.group(2).strip()
        if old_url == escaped_url:
            return match.group(0)
        summary.append(f"`distributionUrl` → Gradle `{profile.gradle_version}`")
        return f"{match.group(1)}{escaped_url}"

    updated = re.sub(
        r"^(distributionUrl\s*=\s*)(.+)$",
        _replace,
        original,
        flags=re.MULTILINE,
    )

    if updated == original:
        return None

    rel_path = to_posix_rel(path, root)
    if not dry_run:
        write_utf8_text(path, updated)

    return FileChange(
        phase="phase1",
        rel_path=rel_path,
        summary=summary,
        diff=make_unified_diff(original, updated, rel_path),
        applied=not dry_run,
    )
