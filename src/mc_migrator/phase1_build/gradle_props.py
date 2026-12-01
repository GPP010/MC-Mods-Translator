from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional, Tuple

from mc_migrator.config import TargetProfile
from mc_migrator.platform_utils import to_posix_rel, write_utf8_text
from mc_migrator.reporting.models import FileChange, make_unified_diff


# Alias frecuentes en proyectos Fabric
KEY_TARGETS = {
    "minecraft_version": lambda p: p.minecraft_version,
    "mc_version": lambda p: p.minecraft_version,
    "loader_version": lambda p: p.loader_version,
    "fabric_loader_version": lambda p: p.loader_version,
    "fabric_version": lambda p: p.fabric_api_version,
    "fabric_api_version": lambda p: p.fabric_api_version,
    "loom_version": lambda p: p.loom_version,
    "fabric_loom_version": lambda p: p.loom_version,
}

OBSOLETE_YARN_KEYS = {"yarn_mappings", "yarn_version", "mappings_version"}


def update_gradle_properties(
    path: Path,
    root: Path,
    profile: TargetProfile,
    dry_run: bool = False,
) -> Optional[FileChange]:
    """Actualiza gradle.properties preservando comentarios, espacios y orden original."""
    original = path.read_text(encoding="utf-8")
    lines = original.splitlines(keepends=True)
    new_lines: List[str] = []
    summary: List[str] = []

    prop_re = re.compile(r"^(\s*)([A-Za-z0-9_.-]+)(\s*[=:]\s*)(.*?)(\r?\n?)$")

    for line in lines:
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#") or stripped.startswith("!"):
            new_lines.append(line)
            continue

        m = prop_re.match(line)
        if not m:
            new_lines.append(line)
            continue

        indent, key, sep, old_val, eol = m.groups()
        old_val_clean = old_val.strip()

        if key in OBSOLETE_YARN_KEYS:
            if profile.drop_yarn_mappings:
                comment = (
                    f"{indent}# [mc-migrate] Eliminado para MC {profile.minecraft_version} "
                    f"(desofuscado nativo, sin Yarn): {key}={old_val_clean}{eol}"
                )
                new_lines.append(comment)
                summary.append(f"Comentada propiedad obsoleta `{key}` (MC {profile.minecraft_version} no usa Yarn)")
                continue
            elif profile.yarn_mappings and old_val_clean != profile.yarn_mappings:
                new_lines.append(f"{indent}{key}{sep}{profile.yarn_mappings}{eol}")
                summary.append(f"`{key}`: `{old_val_clean}` → `{profile.yarn_mappings}`")
                continue
            else:
                new_lines.append(line)
                continue

        if key in KEY_TARGETS:
            target_val = KEY_TARGETS[key](profile)
            if old_val_clean != target_val:
                new_lines.append(f"{indent}{key}{sep}{target_val}{eol}")
                summary.append(f"`{key}`: `{old_val_clean}` → `{target_val}`")
            else:
                new_lines.append(line)
            continue

        new_lines.append(line)

    updated = "".join(new_lines)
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
