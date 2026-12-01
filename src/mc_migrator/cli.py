from __future__ import annotations

from pathlib import Path
from typing import List, Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table

from mc_migrator import __version__
from mc_migrator.config import REPO_ROOT, list_catalog_versions, load_profile
from mc_migrator.phase1_build import detect_project
from mc_migrator.phase2_ast import validate_ruleset_file
from mc_migrator.phase2_ast.mapping_bridge import fetch_and_cache_mapping_bridge
from mc_migrator.phase3_verify import check_environment
from mc_migrator.pipeline import run_batch_migration, run_migration_pipeline
from mc_migrator.platform_utils import get_app_cache_dir, get_os_label
from mc_migrator.ui import start_ui_server
from mc_migrator.wizard import run_interactive_wizard

app = typer.Typer(
    name="mc-migrate",
    help=(
        "Migrador determinista (local-first, sin LLM) de mods de Minecraft Fabric "
        "hacia cualquier versión desde 1.20.2 en adelante.\n\n"
        "Uso rápido:\n"
        "  ./start.sh                                 (abre la UI local en el navegador)\n"
        "  ./start.sh wizard                          (asistente interactivo en terminal)\n"
        "  ./start.sh versions                        (ver versiones disponibles)\n"
        "  ./start.sh inspect /ruta/mod --to 1.21.4\n"
        "  ./start.sh migrate /ruta/mod --to 26.3 --dry-run"
    ),
    no_args_is_help=True,
    add_completion=False,
)

console = Console()


@app.command()
def ui(
    port: int = typer.Option(8765, "--port", "-p", help="Puerto local inicial (127.0.0.1)."),
    no_browser: bool = typer.Option(False, "--no-browser", help="No abrir automáticamente el navegador."),
) -> None:
    """Inicia la interfaz gráfica web 100% local (`127.0.0.1`)."""
    start_ui_server(host="127.0.0.1", port=port, open_browser=not no_browser)


@app.command()
def wizard() -> None:
    """Abre el asistente interactivo en terminal."""
    run_interactive_wizard()


@app.command()
def versions() -> None:
    """Lista todas las versiones de Minecraft soportadas en el catálogo (1.20.2 → 26.3+)."""
    entries = list_catalog_versions()
    table = Table(
        title="Versiones Fabric soportadas (puedes elegir cualquiera >= 1.20.2 con `--to`)",
        show_header=True,
        header_style="bold cyan",
    )
    table.add_column("Minecraft", style="bold green")
    table.add_column("Java", justify="center")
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
            "Oficiales (sin Yarn)" if e.unobfuscated else (e.yarn_mappings or "-"),
        )
    console.print(table)
    console.print(
        "[dim]También puedes pasar cualquier otra versión >= 1.20.2 (ej. `--to 1.21.2` o `--to 26.4`); "
        "añade `--online` para consultar Yarn/Loader exactos en Fabric Meta API.[/]"
    )


@app.command()
def inspect(
    mod_dir: Path = typer.Argument(..., exists=True, file_okay=False, resolve_path=True, help="Carpeta raíz del mod."),
    to: str = typer.Option("26.3", "--to", "-t", help="Versión objetivo de Minecraft (>= 1.20.2)."),
    target_loader: str = typer.Option("auto", "--target-loader", "-l", help="Loader destino: `auto`, `fabric` o `neoforge`."),
    profile: Optional[Path] = typer.Option(None, "--profile", "-p", help="Perfil objetivo YAML personalizado."),
    online: bool = typer.Option(False, "--online", help="Consulta Fabric Meta API si la versión no está en catálogo."),
) -> None:
    """Analiza un mod (Fabric/NeoForge/Forge) en modo solo lectura y compara con el destino."""
    info = detect_project(mod_dir)
    from mc_migrator.pipeline import resolve_target_loader
    eff_loader = resolve_target_loader(info.loader, target_loader)
    try:
        target = load_profile(
            profile_path=profile,
            target_version=to if profile is None else None,
            online_lookup=online,
            target_loader=eff_loader,
        )
    except Exception as exc:
        console.print(f"[bold red]Error:[/] {exc}")
        raise typer.Exit(code=1)

    console.print(
        Panel.fit(
            f"[bold cyan]{info.mod_name or mod_dir.name}[/] ([dim]{info.mod_id or 'sin id'}[/])\n"
            f"Loader: [bold]{info.loader}[/] | Mappings detectados: [bold]{info.detected_mappings}[/] | "
            f"DSL Gradle: [bold]{info.build_dsl}[/]",
            title=f"Inspección del Mod → Objetivo {target.display_name}",
        )
    )

    table = Table(title=f"Estado actual vs Objetivo {target.minecraft_version}", show_header=True, header_style="bold magenta")
    table.add_column("Componente", style="cyan")
    table.add_column("Actual")
    table.add_column(f"Objetivo {target.minecraft_version}", style="green")

    props = info.current_properties
    table.add_row("Minecraft", props.get("minecraft_version", info.current_depends.get("minecraft", "?")), target.minecraft_version)
    table.add_row("Fabric Loader", props.get("loader_version", info.current_depends.get("fabricloader", "?")), target.loader_version)
    table.add_row("Fabric API", props.get("fabric_version", props.get("fabric_api_version", "?")), target.fabric_api_version)
    table.add_row("Gradle Wrapper", info.current_gradle_version or "?", target.gradle_version)
    table.add_row("Java (fabric.mod.json)", info.current_depends.get("java", "?"), target.fabric_mod_json.java)
    table.add_row(
        "Mappings / Yarn",
        props.get("yarn_mappings", info.detected_mappings),
        "Eliminado (desofuscado nativo)" if target.unobfuscated else (target.yarn_mappings or "Yarn"),
    )
    console.print(table)

    summary = Table(show_header=False, box=None)
    summary.add_row("Archivos `.java`:", str(len(info.java_files)))
    summary.add_row("Archivos `*.mixins.json`:", str(len(info.mixin_json_files)))
    summary.add_row("Carpetas datapack legacy:", str(len(info.legacy_datapack_dirs)))
    summary.add_row("Shaders detectados:", str(len(info.shader_files)))
    console.print(summary)

    console.print("\n[bold green]Siguiente paso sugerido:[/] ejecuta primero una simulación segura:")
    console.print(f"  [bold]./start.sh migrate \"{mod_dir}\" --to {target.minecraft_version} --dry-run[/]")


@app.command()
def migrate(
    mod_dir: Path = typer.Argument(..., exists=True, file_okay=False, resolve_path=True, help="Carpeta raíz del mod."),
    to: str = typer.Option("26.3", "--to", "-t", help="Versión objetivo de Minecraft (cualquiera >= 1.20.2)."),
    target_loader: str = typer.Option("auto", "--target-loader", "-l", help="Loader destino: `auto`, `fabric` o `neoforge`."),
    output: Optional[Path] = typer.Option(None, "--output", "-o", help="Directorio de salida (solo en modo `copy`)."),
    mode: str = typer.Option("copy", "--mode", "-m", help="Aislamiento: `copy` (por defecto, seguro) o `git-branch`."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Simula la migración sin modificar ningún archivo."),
    overwrite: bool = typer.Option(False, "--overwrite", help="Sobrescribe `--output` si ya existe."),
    mappings: str = typer.Option("auto", "--mappings", help="Mappings origen: `auto`, `yarn` o `mojang`."),
    profile: Optional[Path] = typer.Option(None, "--profile", "-p", help="Perfil objetivo YAML personalizado."),
    online: bool = typer.Option(False, "--online", help="Consulta Fabric Meta API para versiones no catalogadas."),
    rules: Optional[List[Path]] = typer.Option(None, "--rules", "-r", help="Archivos o carpetas YAML extra de reglas AST."),
    mappings_file: Optional[Path] = typer.Option(None, "--mappings-file", help="Archivo Tiny v2 (`.tiny` o `.jar`) con mappings adicionales."),
    build: bool = typer.Option(False, "--build", help="Ejecuta `./gradlew build` tras migrar y parsea errores."),
    auto_fix: bool = typer.Option(True, "--auto-fix/--no-auto-fix", help="Aplica quick-fixes deterministas de `javac` (sin LLM) si `--build` falla."),
    java_home: Optional[Path] = typer.Option(None, "--java-home", help="Ruta al JDK adecuado para `--build`."),
    report: Optional[Path] = typer.Option(None, "--report", help="Ruta personalizada para guardar MIGRATION_REPORT.md."),
    show_diff: bool = typer.Option(False, "--show-diff", help="Muestra los unified diffs en la terminal."),
) -> None:
    """Migra un mod Fabric hacia cualquier versión de Minecraft >= 1.20.2 de forma determinista y segura."""
    try:
        mig_report, written_report = run_migration_pipeline(
            source_dir=mod_dir,
            target_version=to if profile is None else None,
            target_loader=target_loader,
            profile_path=profile,
            online_lookup=online,
            mode=mode,
            output_dir=output,
            dry_run=dry_run,
            overwrite=overwrite,
            mappings_mode=mappings,
            extra_rules=rules,
            mappings_file=mappings_file,
            run_build=build,
            auto_fix=auto_fix,
            java_home=java_home,
            report_path=report,
        )
    except Exception as exc:
        console.print(f"[bold red]Error:[/] {exc}")
        raise typer.Exit(code=1)

    badge = "[bold yellow]DRY-RUN (simulación)[/]" if dry_run else "[bold green]MIGRACIÓN COMPLETADA[/]"
    console.print(
        Panel.fit(
            f"{badge}\n"
            f"Mod: [bold]{mig_report.mod_name or mod_dir.name}[/] (`{mig_report.detected_loader}` / `{mig_report.detected_mappings}`)\n"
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
    stats.add_row(
        "Cobertura `net.minecraft.*`",
        f"{mig_report.coverage_percent:.1f}%",
        f"{mig_report.total_mc_imports} imports MC analizados ({len(mig_report.unmapped_imports)} sin mapear)",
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
        for item in mig_report.manual_reviews[:12]:
            color = {"error": "red", "warning": "yellow", "info": "blue"}.get(item.severity, "white")
            loc = f"{item.rel_path}:{item.line}" if item.line else item.rel_path
            console.print(f"  [{color}][{item.severity.upper()}][/] [bold]{loc}[/] — {item.reason}")
            if item.suggestion:
                console.print(f"      [dim]Sugerencia: {item.suggestion}[/]")
        if len(mig_report.manual_reviews) > 12:
            console.print(f"  [dim]... y {len(mig_report.manual_reviews) - 12} más en el reporte Markdown.[/]")

    if mig_report.build_check.attempted:
        if mig_report.build_check.succeeded:
            console.print(f"\n[bold green]Build `./gradlew build` OK[/] en {mig_report.build_check.duration_seconds:.1f}s")
        else:
            console.print(
                f"\n[bold red]Build `./gradlew build` falló[/] "
                f"({len(mig_report.build_check.errors)} errores parseados)."
            )
            for err in mig_report.build_check.errors[:8]:
                loc = f"{err.rel_path}:{err.line}" if err.rel_path and err.line else err.category
                console.print(f"  [red]- [{err.category}][/] {loc}: {err.message}")
                if err.hint:
                    console.print(f"      [dim]Pista: {err.hint}[/]")
    elif mig_report.build_check.skipped_reason:
        console.print(f"\n[yellow]Build omitido:[/] {mig_report.build_check.skipped_reason}")

    if written_report:
        console.print(f"\n[bold green]Reporte guardado en:[/] [cyan]{written_report}[/]")
    elif dry_run:
        console.print("\n[dim]Modo dry-run: no se escribió ningún archivo. Quita `--dry-run` para aplicar los cambios.[/]")


@app.command("validate-rules")
def validate_rules(
    rules_path: Path = typer.Argument(
        REPO_ROOT / "rules",
        help="Archivo YAML o carpeta con reglas AST a validar (recursivo).",
    ),
) -> None:
    """Valida la sintaxis y esquema de todos los archivos YAML de reglas AST."""
    path = rules_path.resolve()
    files = sorted(list(path.rglob("*.yaml")) + list(path.rglob("*.yml"))) if path.is_dir() else [path]
    if not files:
        console.print(f"[yellow]No se encontraron archivos YAML en {path}[/]")
        raise typer.Exit(code=1)

    table = Table(title="Validación de Reglas AST", show_header=True, header_style="bold cyan")
    table.add_column("Archivo")
    table.add_column("Rango objetivo")
    table.add_column("Mappings")
    table.add_column("Reglas", justify="right")
    table.add_column("Estado")

    has_errors = False
    total_rules = 0
    for f in files:
        rs, errs = validate_ruleset_file(f)
        rel = str(f.relative_to(path)) if path.is_dir() else f.name
        if errs:
            has_errors = True
            table.add_row(rel, "-", "-", "0", f"[red]ERROR ({len(errs)})[/]")
            for e in errs:
                console.print(f"[red]  • {e}[/]")
        elif rs is not None:
            total_rules += len(rs.rules)
            rng = f"{rs.min_target or '1.20.2'} .. {('<' + rs.max_target) if rs.max_target else '+'}"
            table.add_row(rel, rng, rs.mappings_filter, str(len(rs.rules)), "[green]OK[/]")

    console.print(table)
    console.print(f"[bold green]Total de reglas válidas:[/] {total_rules}")
    if has_errors:
        raise typer.Exit(code=1)


@app.command("fetch-mappings")
def fetch_mappings(
    from_mc: str = typer.Option(..., "--from", "-f", help="Versión origen de Minecraft con Yarn (ej. `1.21.1`, `1.20.4`)."),
    to_mc: str = typer.Option("26.3", "--to", "-t", help="Versión destino (ej. `26.3` o `1.21.4`)."),
    mode: str = typer.Option(
        "auto",
        "--mode",
        "-m",
        help="Tipo de puente: `auto`, `yarn-to-mojang` (para 26.1+) o `yarn-to-yarn` (entre dos versiones Yarn).",
    ),
) -> None:
    """Descarga y cruza mappings oficiales (Fabric Maven + Mojang ProGuard) en caché local offline."""
    effective_mode = mode
    if effective_mode == "auto":
        target = load_profile(target_version=to_mc)
        effective_mode = "yarn-to-mojang" if target.unobfuscated else "yarn-to-yarn"

    console.print(f"Construyendo puente determinista [bold cyan]{effective_mode}[/] ({from_mc} → {to_mc})...")
    try:
        out_path, bundle = fetch_and_cache_mapping_bridge(from_mc=from_mc, to_mc=to_mc, mode=effective_mode)
    except Exception as exc:
        console.print(f"[bold red]Error descargando/cruzando mappings:[/] {exc}")
        raise typer.Exit(code=1)

    console.print(
        Panel.fit(
            f"[bold green]Tabla generada y guardada en caché local[/]\n"
            f"Archivo: [cyan]{out_path}[/]\n"
            f"Clases: [bold]{len(bundle.classes)}[/] | Métodos: [bold]{len(bundle.methods)}[/] | Campos: [bold]{len(bundle.fields)}[/]\n"
            f"[dim]Las próximas migraciones la detectarán y usarán automáticamente sin conexión.[/]",
            title="Mapping Bridge (Zero-LLM)",
        )
    )


@app.command("batch")
def batch(
    parent_dir: Path = typer.Argument(..., exists=True, file_okay=False, resolve_path=True, help="Carpeta con múltiples mods."),
    to: str = typer.Option("26.3", "--to", "-t", help="Versión destino (>= 1.20.2)."),
    target_loader: str = typer.Option("auto", "--target-loader", "-l", help="Loader destino: `auto`, `fabric` o `neoforge`."),
    output_dir: Optional[Path] = typer.Option(None, "--output", "-o", help="Carpeta raíz donde guardar las copias migradas."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Simula todos los mods sin modificar archivos."),
    mappings: str = typer.Option("auto", "--mappings", help="Mappings origen: `auto`, `yarn` o `mojang`."),
    mappings_file: Optional[Path] = typer.Option(None, "--mappings-file", help="Archivo Tiny v2 opcional."),
) -> None:
    """Migra por lotes todos los mods (Fabric/NeoForge/Forge) dentro de una carpeta."""
    outcomes = run_batch_migration(
        parent_dir=parent_dir,
        target_version=to,
        target_loader=target_loader,
        output_root=output_dir,
        dry_run=dry_run,
        mappings_mode=mappings,
        mappings_file=mappings_file,
    )
    if not outcomes:
        console.print(f"[yellow]No se encontraron mods Fabric dentro de {parent_dir}[/]")
        raise typer.Exit(code=1)

    table = Table(title=f"Migración por lotes → MC {to} ({'DRY-RUN' if dry_run else 'APLICADO'})", show_header=True)
    table.add_column("Mod", style="cyan")
    table.add_column("Estado")
    table.add_column("F1", justify="right")
    table.add_column("AST", justify="right")
    table.add_column("Cobertura", justify="right")
    table.add_column("Rev. manual", justify="right")

    for oc in outcomes:
        if oc.ok and oc.report is not None:
            hits = sum(len(c.rules_applied) for c in oc.report.phase2_changes)
            table.add_row(
                oc.mod_name,
                "[green]OK[/]",
                str(len(oc.report.phase1_changes)),
                str(hits),
                f"{oc.report.coverage_percent:.1f}%",
                str(len(oc.report.manual_reviews)),
            )
        else:
            table.add_row(oc.mod_name, f"[red]ERROR: {oc.error}[/]", "-", "-", "-", "-")
    console.print(table)


@app.command("check-env")
def check_env(
    to: str = typer.Option("26.3", "--to", "-t", help="Versión objetivo de Minecraft (>= 1.20.2)."),
    profile: Optional[Path] = typer.Option(None, "--profile", "-p", help="Perfil objetivo YAML."),
) -> None:
    """Verifica el entorno local frente a la versión de Minecraft que elijas."""
    target = load_profile(profile_path=profile, target_version=to if profile is None else None)
    status = check_environment()

    table = Table(title=f"Diagnóstico del entorno — {get_os_label()} (Objetivo: MC {target.minecraft_version})", show_header=True)
    table.add_column("Herramienta", style="cyan")
    table.add_column("Detectado")
    table.add_column("Estado")

    table.add_row("Sistema operativo", get_os_label(), "[green]OK (macOS / Windows / Linux)[/]")
    table.add_row("Caché local", str(get_app_cache_dir()), "[green]OK[/]")

    table.add_row("Python", status.python_version, "[green]OK (Fases 1 y 2 listas)[/]")
    table.add_row(
        "Git",
        status.git_version or "No encontrado",
        "[green]OK[/]" if status.git_available else "[yellow]Opcional (solo para --mode git-branch)[/]",
    )
    if status.java_available and status.java_major is not None:
        if status.java_major >= target.java_version:
            java_state = f"[green]OK (Java {status.java_major} >= {target.java_version})[/]"
        else:
            java_state = (
                f"[yellow]Java {status.java_major} detectado; Fases 1 y 2 funcionan igual, "
                f"pero `--build` necesita JDK {target.java_version}[/]"
            )
        table.add_row("Java", status.java_raw_version or f"Java {status.java_major}", java_state)
    else:
        table.add_row("Java", "No encontrado", f"[yellow]Necesario solo para `--build` (JDK {target.java_version})[/]")

    console.print(table)
    if status.java_major is not None and status.java_major < target.java_version:
        console.print(
            f"\n[bold]Nota:[/] Puedes migrar ya mismo con [cyan]./start.sh[/] sin instalar nada más.\n"
            f"Cuando quieras compilar el mod para MC {target.minecraft_version}, instala JDK {target.java_version} "
            f"y pásalo con `--java-home`."
        )


def main() -> None:
    app()


if __name__ == "__main__":
    main()
