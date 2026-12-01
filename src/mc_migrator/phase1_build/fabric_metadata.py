from __future__ import annotations

import json
from pathlib import Path
from typing import List, Optional, Tuple

from mc_migrator.config import TargetProfile
from mc_migrator.platform_utils import to_posix_rel
from mc_migrator.reporting.models import FileChange, ManualReviewItem, make_unified_diff


def update_fabric_mod_json(
    path: Path,
    root: Path,
    profile: TargetProfile,
    dry_run: bool = False,
) -> Tuple[Optional[FileChange], List[ManualReviewItem]]:
    """Actualiza las dependencias de fabric.mod.json hacia Minecraft 26.3 y Java 25."""
    original = path.read_text(encoding="utf-8")
    rel_path = to_posix_rel(path, root)
    reviews: List[ManualReviewItem] = []

    try:
        data = json.loads(original)
    except json.JSONDecodeError as exc:
        reviews.append(
            ManualReviewItem(
                severity="error",
                category="metadata",
                rel_path=rel_path,
                line=exc.lineno,
                rule_id="phase1-invalid-fabric-mod-json",
                reason=f"fabric.mod.json no es JSON válido: {exc.msg}",
                suggestion="Corregir la sintaxis JSON y volver a ejecutar la migración.",
            )
        )
        return None, reviews

    summary: List[str] = []
    depends = data.get("depends")
    if not isinstance(depends, dict):
        depends = {}
        data["depends"] = depends

    fmj_cfg = profile.fabric_mod_json
    updates = [
        ("fabricloader", fmj_cfg.fabricloader),
        ("minecraft", fmj_cfg.minecraft),
        ("java", fmj_cfg.java),
    ]

    for key, target_val in updates:
        old_val = depends.get(key)
        if old_val != target_val:
            depends[key] = target_val
            if old_val is None:
                summary.append(f"Añadido `depends.{key}` = `{target_val}`")
            else:
                summary.append(f"`depends.{key}`: `{old_val}` → `{target_val}`")

    # Fabric API puede declararse como "fabric-api" o el alias antiguo "fabric"
    if "fabric" in depends and "fabric-api" not in depends:
        old_val = depends.pop("fabric")
        depends["fabric-api"] = fmj_cfg.fabric_api
        summary.append(f"Renombrado `depends.fabric` (`{old_val}`) → `depends.fabric-api` (`{fmj_cfg.fabric_api}`)")
    elif "fabric-api" in depends:
        old_val = depends["fabric-api"]
        if old_val != fmj_cfg.fabric_api:
            depends["fabric-api"] = fmj_cfg.fabric_api
            summary.append(f"`depends.fabric-api`: `{old_val}` → `{fmj_cfg.fabric_api}`")

    if not summary:
        return None, reviews

    updated = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if not dry_run:
        path.write_text(updated, encoding="utf-8")

    return (
        FileChange(
            phase="phase1",
            rel_path=rel_path,
            summary=summary,
            diff=make_unified_diff(original, updated, rel_path),
            applied=not dry_run,
        ),
        reviews,
    )


def update_mixin_json(
    path: Path,
    root: Path,
    profile: TargetProfile,
    dry_run: bool = False,
) -> Tuple[Optional[FileChange], List[ManualReviewItem]]:
    """Actualiza `compatibilityLevel` en *.mixins.json a JAVA_25."""
    original = path.read_text(encoding="utf-8")
    rel_path = to_posix_rel(path, root)
    reviews: List[ManualReviewItem] = []

    try:
        data = json.loads(original)
    except json.JSONDecodeError as exc:
        reviews.append(
            ManualReviewItem(
                severity="error",
                category="mixin-config",
                rel_path=rel_path,
                line=exc.lineno,
                rule_id="phase1-invalid-mixin-json",
                reason=f"El archivo de Mixins no es JSON válido: {exc.msg}",
                suggestion="Corregir el JSON manualmente.",
            )
        )
        return None, reviews

    summary: List[str] = []
    old_level = data.get("compatibilityLevel")
    target_level = profile.mixin_compatibility_level
    if old_level != target_level:
        data["compatibilityLevel"] = target_level
        summary.append(f"`compatibilityLevel`: `{old_level}` → `{target_level}`")

    if not summary:
        return None, reviews

    updated = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if not dry_run:
        path.write_text(updated, encoding="utf-8")

    return (
        FileChange(
            phase="phase1",
            rel_path=rel_path,
            summary=summary,
            diff=make_unified_diff(original, updated, rel_path),
            applied=not dry_run,
        ),
        reviews,
    )
