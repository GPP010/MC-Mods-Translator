from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from mc_migrator.config import TargetProfile, load_profile
from mc_migrator.phase1_build import detect_project, run_phase1
from mc_migrator.phase2_ast import run_phase2
from mc_migrator.phase3_verify import apply_deterministic_javac_fixes, build_class_index, run_gradle_build
from mc_migrator.reporting import MigrationReport, write_markdown_report
from mc_migrator.workspace import prepare_workspace


@dataclass
class BatchModOutcome:
    mod_dir: Path
    mod_name: str
    ok: bool
    report: Optional[MigrationReport] = None
    report_path: Optional[Path] = None
    error: Optional[str] = None


def resolve_target_loader(detected_loader: str, requested_target_loader: str) -> str:
    """Resuelve el loader destino (`auto`, `fabric` o `neoforge`)."""
    req = (requested_target_loader or "auto").strip().lower()
    if req in ("fabric", "neoforge"):
        return req
    if req == "auto":
        if detected_loader in ("forge", "neoforge"):
            return "neoforge"
        return "fabric"
    raise ValueError(f"Loader destino no soportado: {requested_target_loader!r}. Usa 'auto', 'fabric' o 'neoforge'.")


def run_migration_pipeline(
    source_dir: Path,
    target_version: Optional[str] = None,
    target_loader: str = "auto",
    profile_path: Optional[Path] = None,
    online_lookup: bool = False,
    mode: str = "copy",
    output_dir: Optional[Path] = None,
    dry_run: bool = False,
    overwrite: bool = False,
    mappings_mode: str = "auto",
    extra_rules: Optional[List[Path]] = None,
    mappings_file: Optional[Path] = None,
    run_build: bool = False,
    auto_fix: bool = True,
    max_autofix_passes: int = 2,
    java_home: Optional[Path] = None,
    report_path: Optional[Path] = None,
) -> Tuple[MigrationReport, Optional[Path]]:
    """Ejecuta el pipeline determinista completo (sin LLM) para Fabric, NeoForge y Forge (incl. cross-loader)."""
    pre_info = detect_project(source_dir)
    effective_target_loader = resolve_target_loader(pre_info.loader, target_loader)

    profile: TargetProfile = load_profile(
        profile_path=profile_path,
        target_version=target_version,
        online_lookup=online_lookup,
        target_loader=effective_target_loader,
    )

    suffix_tag = (
        f"{profile.loader}-{profile.minecraft_version}"
        if pre_info.loader != profile.loader
        else profile.minecraft_version
    )
    ws = prepare_workspace(
        source_dir=source_dir,
        mode=mode,
        output_dir=output_dir,
        target_mc=suffix_tag,
        dry_run=dry_run,
        overwrite=overwrite,
    )

    project = detect_project(ws.working_dir)

    report = MigrationReport(
        source_dir=ws.source_dir,
        working_dir=ws.working_dir,
        isolation_mode=ws.mode,
        git_branch=ws.git_branch,
        dry_run=dry_run,
        profile_id=profile.profile_id,
        target_mc=profile.minecraft_version,
        detected_loader=project.loader,
        target_loader=profile.loader,
        detected_mappings=project.detected_mappings if mappings_mode == "auto" else mappings_mode,
        mod_id=project.mod_id,
        mod_name=project.mod_name,
    )

    # Fase 1: Entorno de compilación y metadatos (mismo loader o cross-loader)
    p1_changes, p1_reviews = run_phase1(project, profile, dry_run=dry_run)
    report.phase1_changes.extend(p1_changes)
    report.manual_reviews.extend(p1_reviews)

    # Fase 2: Transformación determinista AST + conversión entre loaders + Mixins + recursos/modelos
    extra_fqns: List[str] = []
    if project.loader in ("fabric", "neoforge", "forge"):
        p2_changes, res_changes, p2_reviews, active_rulesets, coverage = run_phase2(
            project,
            profile,
            mappings_mode=mappings_mode,
            extra_rules=extra_rules,
            mappings_file=mappings_file,
            dry_run=dry_run,
        )
        report.phase2_changes.extend(p2_changes)
        report.resource_changes.extend(res_changes)
        report.manual_reviews.extend(p2_reviews)
        report.coverage_percent = coverage.coverage_percent
        report.total_mc_imports = coverage.total_mc_imports
        report.unmapped_imports = coverage.unmapped_imports
        for rs in active_rulesets:
            for r in rs.rules:
                if r.type == "rename_type" and "new_fqn" in r.action:
                    extra_fqns.append(r.action["new_fqn"])

    # Fase 3 (determinista, sin LLM): verificación `./gradlew build` + bucle opcional de auto-fix javac
    if run_build:
        if dry_run:
            report.build_check.skipped_reason = "Omitido en modo `--dry-run` (sin cambios escritos en disco)."
        else:
            report.build_check = run_gradle_build(
                ws.working_dir,
                profile=profile,
                java_home=java_home,
            )
            if auto_fix and report.build_check.attempted and not report.build_check.succeeded and report.build_check.errors:
                cls_index = build_class_index(extra_fqns=extra_fqns, scan_loom_jars=True)
                for _ in range(max_autofix_passes):
                    fixes = apply_deterministic_javac_fixes(
                        ws.working_dir,
                        report.build_check.errors,
                        class_index=cls_index,
                        dry_run=False,
                    )
                    if not fixes:
                        break
                    report.phase3_autofix_changes.extend(fixes)
                    report.build_check = run_gradle_build(
                        ws.working_dir,
                        profile=profile,
                        java_home=java_home,
                    )
                    if report.build_check.succeeded:
                        break

    # Guardar reporte Markdown
    written_report: Optional[Path] = None
    if report_path is not None:
        written_report = write_markdown_report(report, report_path.resolve())
    elif not dry_run:
        written_report = write_markdown_report(report, ws.working_dir / "MIGRATION_REPORT.md")

    return report, written_report


def discover_mods_in_dir(parent_dir: Path) -> List[Path]:
    """Encuentra subcarpetas directas que contengan un mod Fabric, NeoForge o Forge."""
    root = parent_dir.resolve()
    mods: List[Path] = []
    if not root.is_dir():
        return mods
    for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not child.is_dir():
            continue
        res = child / "src" / "main" / "resources"
        if (
            (res / "fabric.mod.json").exists()
            or (res / "META-INF" / "neoforge.mods.toml").exists()
            or (res / "META-INF" / "mods.toml").exists()
        ):
            mods.append(child)
    return mods


# Alias compatible con código previo
discover_fabric_mods_in_dir = discover_mods_in_dir


def run_batch_migration(
    parent_dir: Path,
    target_version: str = "26.3",
    target_loader: str = "auto",
    output_root: Optional[Path] = None,
    dry_run: bool = False,
    mappings_mode: str = "auto",
    mappings_file: Optional[Path] = None,
) -> List[BatchModOutcome]:
    """Migra por lotes todos los mods encontrados dentro de `parent_dir`."""
    mod_dirs = discover_mods_in_dir(parent_dir)
    outcomes: List[BatchModOutcome] = []

    for mod_dir in mod_dirs:
        out_dir = (output_root.resolve() / f"{mod_dir.name}-mc{target_version}") if output_root else None
        try:
            rep, rpath = run_migration_pipeline(
                source_dir=mod_dir,
                target_version=target_version,
                target_loader=target_loader,
                mode="copy",
                output_dir=out_dir,
                dry_run=dry_run,
                mappings_mode=mappings_mode,
                mappings_file=mappings_file,
            )
            outcomes.append(
                BatchModOutcome(
                    mod_dir=mod_dir,
                    mod_name=rep.mod_name or mod_dir.name,
                    ok=True,
                    report=rep,
                    report_path=rpath,
                )
            )
        except Exception as exc:
            outcomes.append(
                BatchModOutcome(
                    mod_dir=mod_dir,
                    mod_name=mod_dir.name,
                    ok=False,
                    error=str(exc),
                )
            )

    return outcomes
