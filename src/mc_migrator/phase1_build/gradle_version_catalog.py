from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional

from mc_migrator.config import TargetProfile
from mc_migrator.platform_utils import to_posix_rel, write_utf8_text
from mc_migrator.reporting.models import FileChange, make_unified_diff


TOML_VERSION_TARGETS = {
    "minecraft": lambda p: p.minecraft_version,
    "mc": lambda p: p.minecraft_version,
    "minecraft-version": lambda p: p.minecraft_version,
    "minecraft_version": lambda p: p.minecraft_version,
    "fabric-loader": lambda p: p.loader_version,
    "fabric_loader": lambda p: p.loader_version,
    "fabricLoader": lambda p: p.loader_version,
    "loader": lambda p: p.loader_version,
    "fabric-api": lambda p: p.fabric_api_version,
    "fabric_api": lambda p: p.fabric_api_version,
    "fabricApi": lambda p: p.fabric_api_version,
    "fabric": lambda p: p.fabric_api_version,
    "fabric-loom": lambda p: p.loom_version,
    "fabric_loom": lambda p: p.loom_version,
    "fabricLoom": lambda p: p.loom_version,
    "loom": lambda p: p.loom_version,
}

TOML_YARN_KEYS = {"yarn", "yarn-mappings", "yarn_mappings", "yarnMappings"}


def update_libs_versions_toml(
    path: Path,
    root: Path,
    profile: TargetProfile,
    dry_run: bool = False,
) -> Optional[FileChange]:
    """Actualiza quirúrgicamente la sección `[versions]` de `gradle/libs.versions.toml`."""
    original = path.read_text(encoding="utf-8")
    lines = original.splitlines(keepends=True)
    new_lines: List[str] = []
    summary: List[str] = []

    in_versions_section = False
    section_re = re.compile(r"^\s*\[([^\]]+)\]\s*$")
    kv_re = re.compile(r'^(\s*)([A-Za-z0-9_-]+)(\s*=\s*)(["\'])([^"\']*)(["\'])(.*?)(\r?\n?)$')

    for line in lines:
        sec_m = section_re.match(line.strip())
        if sec_m:
            in_versions_section = (sec_m.group(1).strip() == "versions")
            new_lines.append(line)
            continue

        if not in_versions_section or line.lstrip().startswith("#"):
            new_lines.append(line)
            continue

        m = kv_re.match(line)
        if not m:
            new_lines.append(line)
            continue

        indent, key, eq, q1, old_val, q2, trail, eol = m.groups()

        if key in TOML_YARN_KEYS:
            if profile.drop_yarn_mappings:
                new_lines.append(
                    f"{indent}# [mc-migrate] Eliminado para MC {profile.minecraft_version} "
                    f"(sin Yarn): {key}{eq}{q1}{old_val}{q2}{trail}{eol}"
                )
                summary.append(f"Comentado `[versions].{key}` en `libs.versions.toml` (MC {profile.minecraft_version} no usa Yarn)")
            elif profile.yarn_mappings and old_val != profile.yarn_mappings:
                new_lines.append(f"{indent}{key}{eq}{q1}{profile.yarn_mappings}{q2}{trail}{eol}")
                summary.append(f"`[versions].{key}`: `{old_val}` → `{profile.yarn_mappings}`")
            else:
                new_lines.append(line)
            continue

        if key in TOML_VERSION_TARGETS:
            target_val = TOML_VERSION_TARGETS[key](profile)
            if old_val != target_val:
                new_lines.append(f"{indent}{key}{eq}{q1}{target_val}{q2}{trail}{eol}")
                summary.append(f"`[versions].{key}`: `{old_val}` → `{target_val}`")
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
