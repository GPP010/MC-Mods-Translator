from __future__ import annotations

from typing import List, Tuple

from mc_migrator.config import TargetProfile
from mc_migrator.phase1_build.cross_loader import run_cross_loader_phase1
from mc_migrator.phase1_build.detector import ModProjectInfo
from mc_migrator.phase1_build.fabric_metadata import update_fabric_mod_json, update_mixin_json
from mc_migrator.phase1_build.gradle_build import update_gradle_build
from mc_migrator.phase1_build.gradle_props import update_gradle_properties
from mc_migrator.phase1_build.gradle_version_catalog import update_libs_versions_toml
from mc_migrator.phase1_build.gradle_wrapper import update_gradle_wrapper
from mc_migrator.reporting.models import FileChange, ManualReviewItem


def run_phase1(
    project: ModProjectInfo,
    profile: TargetProfile,
    dry_run: bool = False,
) -> Tuple[List[FileChange], List[ManualReviewItem]]:
    """Ejecuta la Fase 1 para Fabric->Fabric, Forge/NeoForge->NeoForge, Forge/NeoForge->Fabric y Fabric->NeoForge."""
    changes: List[FileChange] = []
    reviews: List[ManualReviewItem] = []

    if project.loader not in ("fabric", "neoforge", "forge"):
        reviews.append(
            ManualReviewItem(
                severity="error",
                category="loader-unsupported",
                rel_path=".",
                line=None,
                rule_id="phase1-loader-check",
                reason=f"No se pudo identificar el loader del mod (`{project.loader}`).",
                suggestion="Verifica que exista `fabric.mod.json`, `META-INF/neoforge.mods.toml` o `META-INF/mods.toml`.",
            )
        )
        return changes, reviews

    # Siempre actualizar Gradle wrapper si existe
    if project.gradle_wrapper_properties and project.gradle_wrapper_properties.exists():
        ch = update_gradle_wrapper(project.gradle_wrapper_properties, project.root, profile, dry_run=dry_run)
        if ch:
            changes.append(ch)

    is_same_fabric = (project.loader == "fabric" and profile.loader == "fabric")

    if is_same_fabric:
        # Flujo quirúrgico existente Fabric -> Fabric
        if project.gradle_properties and project.gradle_properties.exists():
            ch = update_gradle_properties(project.gradle_properties, project.root, profile, dry_run=dry_run)
            if ch:
                changes.append(ch)

        if project.libs_versions_toml and project.libs_versions_toml.exists():
            ch = update_libs_versions_toml(project.libs_versions_toml, project.root, profile, dry_run=dry_run)
            if ch:
                changes.append(ch)

        if project.build_file and project.build_file.exists():
            ch, build_reviews = update_gradle_build(project.build_file, project.root, profile, dry_run=dry_run)
            if ch:
                changes.append(ch)
            reviews.extend(build_reviews)

        if project.fabric_mod_json and project.fabric_mod_json.exists():
            ch, meta_reviews = update_fabric_mod_json(project.fabric_mod_json, project.root, profile, dry_run=dry_run)
            if ch:
                changes.append(ch)
            reviews.extend(meta_reviews)
    else:
        # Conversión entre loaders (Forge/NeoForge -> Fabric, Fabric -> NeoForge) o actualización Forge/NeoForge -> NeoForge
        cl_changes, cl_reviews = run_cross_loader_phase1(project, profile, dry_run=dry_run)
        changes.extend(cl_changes)
        reviews.extend(cl_reviews)

    # Actualizar compatibilityLevel en todos los *.mixins.json para cualquier loader destino
    for mixin_json in project.mixin_json_files:
        if mixin_json.exists():
            ch, mix_reviews = update_mixin_json(mixin_json, project.root, profile, dry_run=dry_run)
            if ch:
                changes.append(ch)
            reviews.extend(mix_reviews)

    return changes, reviews
