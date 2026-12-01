from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, Prompt
from rich.syntax import Syntax
from rich.table import Table

from mc_migrator import __version__
from mc_migrator.config import REPO_ROOT, list_catalog_versions, load_profile
from mc_migrator.phase1_build import detect_project
from mc_migrator.phase2_ast import validate_ruleset_file
from mc_migrator.phase3_verify import check_environment
from mc_migrator.pipeline import run_migration_pipeline
from mc_migrator.platform_utils import clean_dragged_path
from mc_migrator.versioning import ensure_supported_target


console = Console()


def clean_user_path(raw: str) -> Path:
    """Limpia rutas arrastradas en terminal (macOS/Linux/Windows)."""
    return clean_dragged_path(raw)


def prompt_mod_directory() -> Optional[Path]:
    while True:
        raw = Prompt.ask(
            "\n[bold cyan]Ruta a la carpeta del mod[/] [dim](puedes arrastrarla aquí, o escribe `q` para volver)[/]"
        )
        if raw.strip().lower() in {"q", "salir", "exit"}:
            return None
        path = clean_user_path(raw)
        if path.exists() and path.is_dir():
            return path
        console.print(f"[red]No existe esa carpeta:[/] {path}")


def prompt_target_version(default_version: str = "26.3") -> str:
    """Muestra las versiones desde 1.20.2 hasta 26.3 y permite elegir por número o escribir cualquiera >= 1.20.2."""
    entries = list_catalog_versions()
    table = Table(
        title="Versiones objetivo disponibles (1.20.2 en adelante)",
        show_header=True,
        header_style="bold cyan",
    )
    table.add_column("#", justify="right", style="bold yellow")
    table.add_column("Minecraft", style="bold green")
    table.add_column("Java", justify="center")
    table.add_column("Mappings")
    table.add_column("Descripción")

    for idx, entry in enumerate(entries, start=1):
        m_label = "Oficiales (sin Yarn)" if entry.unobfuscated else f"Yarn ({entry.yarn_mappings})"
        table.add_row(
            str(idx),
            entry.minecraft_version,
            f"Java {entry.java_version}",
            m_label,
            entry.label,
        )
    console.print(table)
    console.print(
        "[dim]Escribe el número (1-"
        f"{len(entries)}) o directamente cualquier versión >= 1.20.2 (ej. `1.21.4`, `1.21.7`, `26.3`).[/]"
    )

    while True:
        choice = Prompt.ask("[bold cyan]Versión objetivo[/]", default=default_version).strip()
        if choice.isdigit():
            num = int(choice)
            if 1 <= num <= len(entries):
                return entries[num - 1].minecraft_version
            console.print(f"[red]Número fuera de rango (1-{len(entries)}).[/]")
            continue
        try:
            ver = ensure_supported_target(choice)
            return str(ver)
        except ValueError as exc:
            console.print(f"[red]{exc}[/]")


def _print_migration_summary(mig_report, written_report: Optional[Path], show_diff: bool) -> None:
    badge = "[bold yellow]DRY-RUN (simulación)[/]" if mig_report.dry_run else "[bold green]MIGRACIÓN COMPLETADA[/]"
    console.print(
        Panel.fit(
            f"{badge}\n"
            f"Mod: [bold]{mig_report.mod_name or mig_report.source_dir.name}[/] "
            f"(`{mig_report.detected_loader}` / `{mig_report.detected_mappings}`)\n"
            f"Destino: [cyan]{mig_report.working_dir}[/]"
            + (f"\nRama Git: [magenta]{mig_report.git_branch}[/]" if mig_report.git_branch else ""),
            title=f"MC-Mods-Transformer v{__version__} → MC {mig_report.target_mc}",
        )
    )

    stats = Table(title="Resumen de cambios", show_header=True, header_style="bold cyan")
    stats.add_column("Fase")
    stats.add_column("Archivos", justify="right")
    stats.add_column("Detalle")
    stats.add_row(
        "Fase 1 — Build & Metadatos",
        str(len(mig_report.phase1_changes)),
        ", ".join(c.rel_path for c in mig_report.phase1_changes) or "Sin cambios",
    )
    total_ast_hits = sum(len(c.rules_applied) for c in mig_report.phase2_changes)
    stats.add_row(
        "Fase 2 — AST Java",
        str(len(mig_report.phase2_changes)),
        f"{total_ast_hits} transformaciones deterministas aplicadas",
    )
    stats.add_row(
        "Recursos, Datapacks y Recetas",
        str(len(mig_report.resource_changes)),
        f"{len(mig_report.resource_changes)} elementos actualizados",
    )
    sev = mig_report.count_by_severity()
    stats.add_row(
        "Revisión manual detectada",
        str(len(mig_report.manual_reviews)),
        f"[red]{sev['error']} críticos[/], [yellow]{sev['warning']} avisos[/], [blue]{sev['info']} info[/]",
    )
    console.print(stats)

    if show_diff:
        for ch in mig_report.all_changes:
            if ch.diff:
                console.print(f"\n[bold cyan]--- {ch.rel_path} ---[/]")
                console.print(Syntax(ch.diff, "diff", theme="monokai", line_numbers=False))

    if mig_report.manual_reviews:
        console.print("\n[bold yellow]Elementos para revisión manual:[/]")
        for item in mig_report.manual_reviews[:10]:
            color = {"error": "red", "warning": "yellow", "info": "blue"}.get(item.severity, "white")
            loc = f"{item.rel_path}:{item.line}" if item.line else item.rel_path
            console.print(f"  [{color}][{item.severity.upper()}][/] [bold]{loc}[/] — {item.reason}")
            if item.suggestion:
                console.print(f"      [dim]Sugerencia: {item.suggestion}[/]")
        if len(mig_report.manual_reviews) > 10:
            console.print(f"  [dim]... y {len(mig_report.manual_reviews) - 10} más en el reporte Markdown.[/]")

    if mig_report.build_check.attempted:
        if mig_report.build_check.succeeded:
            console.print(f"\n[bold green]Build `./gradlew build` OK[/] en {mig_report.build_check.duration_seconds:.1f}s")
        else:
            console.print(
                f"\n[bold red]Build `./gradlew build` falló[/] "
                f"({len(mig_report.build_check.errors)} errores parseados)."
            )
    elif mig_report.build_check.skipped_reason:
        console.print(f"\n[yellow]Build omitido:[/] {mig_report.build_check.skipped_reason}")

    if written_report:
        console.print(f"\n[bold green]Reporte guardado en:[/] [cyan]{written_report}[/]")


def _wizard_migrate() -> None:
    mod_dir = prompt_mod_directory()
    if mod_dir is None:
        return

    info = detect_project(mod_dir)
    current_mc = info.current_properties.get("minecraft_version", info.current_depends.get("minecraft", "desconocida"))
    console.print(
        Panel.fit(
            f"Mod detectado: [bold cyan]{info.mod_name or mod_dir.name}[/] (`{info.mod_id or 'N/A'}`)\n"
            f"Loader: [bold]{info.loader}[/] | Versión actual: [bold]{current_mc}[/] | "
            f"Mappings: [bold]{info.detected_mappings}[/] | Archivos Java: [bold]{len(info.java_files)}[/]",
            title="Mod seleccionado",
        )
    )

    if info.loader != "fabric":
        console.print("[bold red]Aviso:[/] Este MVP soporta mods Fabric (`fabric.mod.json` no detectado).")
        if not Confirm.ask("¿Continuar de todos modos?", default=False):
            return

    target_mc = prompt_target_version(default_version="26.3")
    profile = load_profile(target_version=target_mc)
    if profile.synthesized:
        console.print(
            f"[yellow]Versión personalizada `{target_mc}`:[/] toolchain sintetizada automáticamente "
            f"(Java {profile.java_version}, Gradle {profile.gradle_version}, Loom {profile.loom_version})."
        )

    preview_first = Confirm.ask("\n¿Ejecutar primero una simulación segura (`--dry-run`)?", default=True)
    show_diff = Confirm.ask("¿Mostrar diffs en pantalla?", default=False)

    if preview_first:
        mig_report, _ = run_migration_pipeline(
            source_dir=mod_dir,
            target_version=target_mc,
            dry_run=True,
        )
        _print_migration_summary(mig_report, None, show_diff=show_diff)
        if not Confirm.ask(f"\n¿Aplicar ahora la migración hacia MC {target_mc}?", default=True):
            console.print("[dim]Operación cancelada. No se modificó ningún archivo.[/]")
            return

    mode = Prompt.ask(
        "Modo de aislamiento",
        choices=["copy", "git-branch"],
        default="copy",
    )
    run_build = Confirm.ask("¿Intentar compilar con `./gradlew build` al terminar?", default=False)

    try:
        mig_report, written = run_migration_pipeline(
            source_dir=mod_dir,
            target_version=target_mc,
            mode=mode,
            dry_run=False,
            run_build=run_build,
        )
    except Exception as exc:
        console.print(f"[bold red]Error durante la migración:[/] {exc}")
        return

    _print_migration_summary(mig_report, written, show_diff=show_diff)


def _wizard_inspect() -> None:
    mod_dir = prompt_mod_directory()
    if mod_dir is None:
        return
    target_mc = prompt_target_version(default_version="26.3")
    target = load_profile(target_version=target_mc)
    info = detect_project(mod_dir)

    table = Table(title=f"Inspección: {info.mod_name or mod_dir.name} → MC {target.minecraft_version}", show_header=True)
    table.add_column("Componente", style="cyan")
    table.add_column("Actual")
    table.add_column(f"Objetivo {target.minecraft_version}", style="green")

    props = info.current_properties
    table.add_row("Loader", info.loader, target.loader)
    table.add_row("Mappings", info.detected_mappings, "Oficiales (sin Yarn)" if target.unobfuscated else f"Yarn {target.yarn_mappings}")
    table.add_row("Minecraft", props.get("minecraft_version", info.current_depends.get("minecraft", "?")), target.minecraft_version)
    table.add_row("Fabric Loader", props.get("loader_version", info.current_depends.get("fabricloader", "?")), target.loader_version)
    table.add_row("Fabric API", props.get("fabric_version", props.get("fabric_api_version", "?")), target.fabric_api_version)
    table.add_row("Gradle Wrapper", info.current_gradle_version or "?", target.gradle_version)
    table.add_row("Java", info.current_depends.get("java", "?"), target.fabric_mod_json.java)
    table.add_row("Archivos .java / Mixins / Shaders", f"{len(info.java_files)} / {len(info.mixin_json_files)} / {len(info.shader_files)}", "-")
    console.print(table)


def _wizard_validate_rules() -> None:
    rules_root = REPO_ROOT / "rules" / "fabric"
    files = sorted(rules_root.rglob("*.yaml"))
    table = Table(title="Reglas AST cargadas", show_header=True, header_style="bold cyan")
    table.add_column("Archivo")
    table.add_column("Rango objetivo")
    table.add_column("Mappings")
    table.add_column("Reglas", justify="right")
    table.add_column("Estado")

    total = 0
    for f in files:
        rs, errs = validate_ruleset_file(f)
        rel = str(f.relative_to(rules_root))
        if errs or rs is None:
            table.add_row(rel, "-", "-", "0", f"[red]ERROR ({len(errs)})[/]")
        else:
            total += len(rs.rules)
            rng = f"{rs.min_target or '1.20.2'} .. {('<' + rs.max_target) if rs.max_target else '+'}"
            table.add_row(rel, rng, rs.mappings_filter, str(len(rs.rules)), "[green]OK[/]")
    console.print(table)
    console.print(f"[bold green]Total de reglas deterministas listas:[/] {total}")


def _wizard_check_env() -> None:
    status = check_environment()
    table = Table(title="Entorno local", show_header=True)
    table.add_column("Herramienta", style="cyan")
    table.add_column("Detectado")
    table.add_row("Python", status.python_version)
    table.add_row("Git", status.git_version or "No encontrado")
    table.add_row("Java", status.java_raw_version or "No encontrado")
    console.print(table)
    console.print(
        "[dim]Nota: Fases 1 y 2 funcionan solo con Python. Para `--build` necesitarás Java 17 (1.20.2-1.20.4), "
        "Java 21 (1.20.5-1.21.11) o Java 25 (26.1+).[/]"
    )


def run_interactive_wizard() -> None:
    """Asistente interactivo principal lanzado por `./start.sh`."""
    console.print(
        Panel.fit(
            f"[bold cyan]MC-Mods-Transformer v{__version__}[/]\n"
            "Migrador determinista (local-first, sin LLM) para mods Fabric\n"
            "[green]Soporta cualquier versión desde Minecraft 1.20.2 hasta 26.3+[/]",
            border_style="cyan",
        )
    )

    while True:
        console.print("\n[bold]¿Qué quieres hacer?[/]")
        console.print("  [bold yellow]1[/] — Migrar un mod (elegir versión destino 1.20.2 → 26.3+)")
        console.print("  [bold yellow]2[/] — Inspeccionar un mod (solo lectura)")
        console.print("  [bold yellow]3[/] — Ver catálogo de versiones soportadas")
        console.print("  [bold yellow]4[/] — Validar reglas AST")
        console.print("  [bold yellow]5[/] — Comprobar entorno local")
        console.print("  [bold yellow]0[/] — Salir")

        choice = Prompt.ask("\n[bold cyan]Elige una opción[/]", choices=["0", "1", "2", "3", "4", "5"], default="1")
        if choice == "0":
            console.print("[dim]¡Hasta luego![/]")
            break
        elif choice == "1":
            _wizard_migrate()
        elif choice == "2":
            _wizard_inspect()
        elif choice == "3":
            entries = list_catalog_versions()
            table = Table(title="Catálogo Fabric (1.20.2 → 26.3+)", show_header=True, header_style="bold cyan")
            table.add_column("MC", style="bold green")
            table.add_column("Java")
            table.add_column("Gradle")
            table.add_column("Loom")
            table.add_column("Loader")
            table.add_column("Fabric API")
            table.add_column("Mappings")
            for e in entries:
                table.add_row(
                    e.minecraft_version,
                    str(e.java_version),
                    e.gradle_version,
                    e.loom_version,
                    e.loader_version,
                    e.fabric_api_version,
                    "Oficial (sin Yarn)" if e.unobfuscated else (e.yarn_mappings or "-"),
                )
            console.print(table)
        elif choice == "4":
            _wizard_validate_rules()
        elif choice == "5":
            _wizard_check_env()
