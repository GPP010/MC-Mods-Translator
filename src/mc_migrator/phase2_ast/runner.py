from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Tuple

from mc_migrator.config import REPO_ROOT, TargetProfile
from mc_migrator.phase1_build.detector import ModProjectInfo
from mc_migrator.phase2_ast.coverage_audit import CoverageReport, audit_translation_coverage
from mc_migrator.phase2_ast.loader_converter import (
    collect_forge_deferred_holders,
    convert_fabric_file_to_neoforge,
    convert_forge_like_file_to_fabric,
    convert_forge_to_neoforge_structural,
)
from mc_migrator.phase2_ast.mapping_bridge import discover_cached_mapping_file
from mc_migrator.phase2_ast.project_index import build_project_index
from mc_migrator.phase2_ast.resource_migrator import run_resource_migrations
from mc_migrator.phase2_ast.rule_schema import AstRule, RuleSet, load_rulesets
from mc_migrator.phase2_ast.tiny_mappings import bundle_to_ast_rules, load_tiny_mappings_file
from mc_migrator.phase2_ast.transformer import transform_java_source
from mc_migrator.platform_utils import to_posix_rel, write_utf8_text
from mc_migrator.reporting.models import FileChange, ManualReviewItem, make_unified_diff
from mc_migrator.versioning import V_1_21_2, version_in_range


CROSS_LOADER_RULES_DIR = REPO_ROOT / "rules" / "cross_loader"


def _select_cross_loader_rule_paths(source_loader: str, target_loader: str) -> List[Path]:
    paths: List[Path] = []
    if source_loader == "forge" and target_loader == "neoforge":
        p = CROSS_LOADER_RULES_DIR / "forge-to-neoforge.yaml"
        if p.exists():
            paths.append(p)
    elif source_loader in ("forge", "neoforge") and target_loader == "fabric":
        p = CROSS_LOADER_RULES_DIR / "forge-like-to-fabric.yaml"
        if p.exists():
            paths.append(p)
    elif source_loader == "fabric" and target_loader == "neoforge":
        p = CROSS_LOADER_RULES_DIR / "fabric-to-neoforge.yaml"
        if p.exists():
            paths.append(p)
    return paths


def run_phase2(
    project: ModProjectInfo,
    profile: TargetProfile,
    mappings_mode: str = "auto",
    extra_rules: Optional[List[Path]] = None,
    mappings_file: Optional[Path] = None,
    auto_discover_mappings: bool = True,
    dry_run: bool = False,
) -> Tuple[List[FileChange], List[FileChange], List[ManualReviewItem], List[RuleSet], CoverageReport]:
    """Ejecuta la Fase 2 determinista: AST Java + conversión entre loaders + Mixins + recursos + auditoría."""
    effective_mappings = project.detected_mappings if mappings_mode == "auto" else mappings_mode
    if effective_mappings == "unknown":
        effective_mappings = "mojang" if (profile.loader == "neoforge" or profile.unobfuscated) else "yarn"

    target_ver = profile.mc_version_obj
    # NeoForge siempre usa nombres oficiales de Mojang (si viene de Fabric Yarn, activar traducción Yarn -> Mojang)
    needs_yarn_to_mojang = (effective_mappings == "yarn") and (
        profile.unobfuscated or profile.loader == "neoforge"
    )

    rule_paths = profile.resolve_rule_paths(effective_mappings, extra_rules=extra_rules)
    rule_paths.extend(_select_cross_loader_rule_paths(project.loader, profile.loader))
    loaded_rulesets = load_rulesets(rule_paths)

    active_rulesets: List[RuleSet] = []
    all_rules: List[AstRule] = []
    for rs in loaded_rulesets:
        is_cross_rs = rs.source_file is not None and CROSS_LOADER_RULES_DIR in rs.source_file.parents
        # Si vamos de Fabric Yarn -> NeoForge < 26.1, también incluir los rulesets Yarn->Mojang de 26.1+ (excepto flags 26.3)
        allow_yarn_mojang_for_nf = (
            needs_yarn_to_mojang
            and not profile.unobfuscated
            and rs.id in {
                "fabric-26.3-yarn-to-mojang-core",
                "fabric-26.3-yarn-extended-classes",
                "fabric-26.3-yarn-extended-methods",
                "fabric-26.3-events-and-components",
            }
        )
        if not is_cross_rs and not allow_yarn_mojang_for_nf:
            if not version_in_range(target_ver, rs.min_target, rs.max_target):
                continue
        if rs.mappings_filter == "yarn" and effective_mappings != "yarn":
            continue
        if rs.mappings_filter == "mojang" and effective_mappings != "mojang":
            continue

        matched_rules = [
            r
            for r in rs.rules
            if (is_cross_rs or allow_yarn_mojang_for_nf or version_in_range(target_ver, r.min_target, r.max_target))
        ]
        if matched_rules:
            active_rulesets.append(rs)
            all_rules.extend(matched_rules)

    # Cargar mappings externos Tiny v2 explícitos o autodescubiertos en caché local / Loom
    effective_mappings_file = mappings_file
    if effective_mappings_file is None and auto_discover_mappings and effective_mappings == "yarn":
        current_mc = project.current_properties.get("minecraft_version")
        effective_mappings_file = discover_cached_mapping_file(
            from_mc=current_mc,
            to_mc=profile.minecraft_version,
            unobfuscated_target=(profile.unobfuscated or profile.loader == "neoforge"),
        )

    if effective_mappings_file is not None and effective_mappings_file.exists():
        try:
            existing_types = {r.match["old_fqn"] for r in all_rules if r.type == "rename_type"}
            bundle = load_tiny_mappings_file(effective_mappings_file)
            all_rules.extend(bundle_to_ast_rules(bundle, existing_type_keys=existing_types))
        except Exception:
            if mappings_file is not None:
                raise

    type_aliases: Dict[str, str] = {
        r.match["old_fqn"]: r.action["new_fqn"]
        for r in all_rules
        if r.type == "rename_type"
    }
    project_index = build_project_index(project.java_files, type_aliases=type_aliases)

    # Si convertimos Forge/NeoForge -> Fabric, recopilar todos los holders DeferredRegister del proyecto
    forge_to_fabric = project.loader in ("forge", "neoforge") and profile.loader == "fabric"
    fabric_to_neoforge = project.loader == "fabric" and profile.loader == "neoforge"
    forge_to_neoforge = project.loader == "forge" and profile.loader == "neoforge"
    project_holders = collect_forge_deferred_holders(project.java_files) if forge_to_fabric else set()
    mod_id_fallback = project.mod_id or "migratedmod"

    java_changes: List[FileChange] = []
    manual_reviews: List[ManualReviewItem] = []
    post_transform_contents: Dict[str, str] = {}
    should_inject_reg_keys = (target_ver >= V_1_21_2) and not fabric_to_neoforge

    for java_file in project.java_files:
        rel_path = to_posix_rel(java_file, project.root)
        original = java_file.read_text(encoding="utf-8", errors="replace")

        updated, hits, file_reviews = transform_java_source(
            original,
            rel_path,
            all_rules,
            project_index=project_index,
            translate_mixins=(profile.unobfuscated or needs_yarn_to_mojang),
            inject_registry_keys=should_inject_reg_keys,
            unobfuscated_target=(profile.unobfuscated or profile.loader == "neoforge"),
        )

        # Conversión estructural entre loaders (después de los renombres de tipos/métodos)
        if forge_to_fabric:
            updated, cl_hits = convert_forge_like_file_to_fabric(
                updated,
                profile=profile,
                mod_id_fallback=mod_id_fallback,
                project_holders=project_holders,
            )
            hits.extend(cl_hits)
        elif fabric_to_neoforge:
            updated, cl_hits = convert_fabric_file_to_neoforge(
                updated,
                profile=profile,
                mod_id_fallback=mod_id_fallback,
            )
            hits.extend(cl_hits)
        elif forge_to_neoforge:
            updated, cl_hits = convert_forge_to_neoforge_structural(updated)
            hits.extend(cl_hits)

        post_transform_contents[rel_path] = updated
        manual_reviews.extend(file_reviews)

        if updated != original:
            if not dry_run:
                write_utf8_text(java_file, updated)

            unique_summaries = list(dict.fromkeys(h.summary for h in hits))
            java_changes.append(
                FileChange(
                    phase="phase2",
                    rel_path=rel_path,
                    summary=unique_summaries[:15],
                    diff=make_unified_diff(original, updated, rel_path),
                    rules_applied=hits,
                    applied=not dry_run,
                )
            )

    coverage = audit_translation_coverage(
        post_transform_contents,
        unobfuscated_target=(profile.unobfuscated or profile.loader == "neoforge"),
    )
    resource_changes, resource_reviews = run_resource_migrations(project, profile, dry_run=dry_run)
    manual_reviews.extend(resource_reviews)

    return java_changes, resource_changes, manual_reviews, active_rulesets, coverage
