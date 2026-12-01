from __future__ import annotations

from pathlib import Path
from typing import List

from mc_migrator.reporting.models import FileChange, ManualReviewItem, MigrationReport


SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}
SEVERITY_BADGE = {"error": "CRÍTICO", "warning": "AVISO", "info": "INFO"}


def render_markdown_report(report: MigrationReport, include_diffs: bool = True) -> str:
    """Genera un reporte completo y accionable en formato Markdown."""
    lines: List[str] = []
    sev_counts = report.count_by_severity()

    lines.append(f"# Reporte de Migración — Minecraft {report.target_mc}")
    lines.append("")
    lines.append(f"- **Fecha:** {report.started_at}")
    lines.append(f"- **Mod:** `{report.mod_name or 'Desconocido'}` (`{report.mod_id or 'N/A'}`)")
    lines.append(
        f"- **Conversión de loader:** `{report.detected_loader}` → `{report.target_loader}` "
        f"(mappings origen: `{report.detected_mappings}`)"
    )
    lines.append(f"- **Perfil objetivo:** `{report.profile_id}`")
    lines.append(f"- **Origen:** `{report.source_dir}`")
    lines.append(f"- **Directorio de trabajo:** `{report.working_dir}`")
    lines.append(f"- **Aislamiento:** `{report.isolation_mode}`" + (f" (rama `{report.git_branch}`)" if report.git_branch else ""))
    lines.append(f"- **Modo:** `{'DRY-RUN (sin escritura en disco)' if report.dry_run else 'APLICADO'}`")
    lines.append("")

    # Resumen cuantitativo
    lines.append("## Resumen Ejecutivo")
    lines.append("")
    lines.append("| Métrica | Valor |")
    lines.append("| :--- | :---: |")
    lines.append(f"| Archivos modificados — Fase 1 (Build & Metadatos) | {len(report.phase1_changes)} |")
    lines.append(f"| Archivos Java modificados — Fase 2 (AST) | {len(report.phase2_changes)} |")
    lines.append(f"| Transformaciones AST aplicadas | {sum(len(c.rules_applied) for c in report.phase2_changes)} |")
    lines.append(f"| Cobertura de traducción `net.minecraft.*` | {report.coverage_percent:.1f}% ({report.total_mc_imports} imports) |")
    lines.append(f"| Auto-fixes deterministas `javac` (Fase 3) | {len(report.phase3_autofix_changes)} |")
    lines.append(f"| Recursos / Datapacks / Modelos migrados | {len(report.resource_changes)} |")
    lines.append(
        f"| Elementos para revisión manual | {len(report.manual_reviews)} "
        f"(Críticos: {sev_counts['error']}, Avisos: {sev_counts['warning']}, Info: {sev_counts['info']}) |"
    )
    if report.build_check.attempted:
        status_txt = "OK" if report.build_check.succeeded else f"FALLÓ ({len(report.build_check.errors)} errores detectados)"
        lines.append(f"| Verificación `./gradlew build` | {status_txt} |")
    elif report.build_check.skipped_reason:
        lines.append(f"| Verificación `./gradlew build` | Omitida ({report.build_check.skipped_reason}) |")
    else:
        lines.append("| Verificación `./gradlew build` | No ejecutada (usa `--build`) |")
    lines.append("")

    # Fase 1
    lines.append("## Fase 1 — Entorno de Compilación y Metadatos")
    lines.append("")
    if not report.phase1_changes:
        lines.append("_Sin cambios necesarios en Fase 1._")
        lines.append("")
    else:
        for ch in report.phase1_changes:
            lines.extend(_render_file_change(ch, include_diffs=include_diffs))

    # Fase 2 (AST)
    lines.append("## Fase 2 — Transformaciones Deterministas (AST)")
    lines.append("")
    if not report.phase2_changes:
        lines.append("_Sin archivos Java modificados en Fase 2._")
        lines.append("")
    else:
        for ch in report.phase2_changes:
            lines.extend(_render_file_change(ch, include_diffs=include_diffs))

    # Recursos / Datapacks
    if report.resource_changes:
        lines.append("## Recursos, Datapacks y Modelos")
        lines.append("")
        for ch in report.resource_changes:
            lines.extend(_render_file_change(ch, include_diffs=include_diffs))

    # Cobertura de traducción (imports Yarn/legacy sin mapear)
    if report.unmapped_imports:
        lines.append("## Símbolos `net.minecraft.*` pendientes de mapear")
        lines.append("")
        lines.append(
            "Estos imports no tuvieron regla directa (puedes cubrirlos con `./start.sh fetch-mappings` "
            "o añadiendo un archivo Tiny v2 / YAML):"
        )
        lines.append("")
        for fqn, files in report.unmapped_imports.items():
            lines.append(f"- `{fqn}` — en {', '.join(f'`{f}`' for f in files)}")
        lines.append("")

    # Auto-fixes deterministas Fase 3
    if report.phase3_autofix_changes:
        lines.append("## Fase 3 — Auto-reparaciones deterministas (`javac`, sin LLM)")
        lines.append("")
        for ch in report.phase3_autofix_changes:
            lines.extend(_render_file_change(ch, include_diffs=include_diffs))

    # Checklist de revisión manual
    lines.append("## Checklist de Revisión Manual")
    lines.append("")
    if not report.manual_reviews:
        lines.append("No se detectaron elementos que requieran revisión manual.")
        lines.append("")
    else:
        ordered = sorted(
            report.manual_reviews,
            key=lambda it: (SEVERITY_ORDER.get(it.severity, 9), it.rel_path, it.line or 0),
        )
        for item in ordered:
            badge = SEVERITY_BADGE.get(item.severity, item.severity.upper())
            loc = f"`{item.rel_path}:{item.line}`" if item.line else f"`{item.rel_path}`"
            lines.append(f"- [ ] **[{badge}]** {loc} (`{item.category}` / `{item.rule_id}`)")
            lines.append(f"  - **Motivo:** {item.reason}")
            if item.suggestion:
                lines.append(f"  - **Acción sugerida:** {item.suggestion}")
            if item.snippet:
                lines.append(f"  - **Código:** `{item.snippet}`")
        lines.append("")

    # Fase 3 (diagnóstico de build si se ejecutó)
    if report.build_check.attempted:
        lines.append("## Verificación de Compilación (`./gradlew build`)")
        lines.append("")
        lines.append(f"- **Comando:** `{report.build_check.command}`")
        lines.append(f"- **Duración:** {report.build_check.duration_seconds:.1f}s")
        lines.append(f"- **Resultado:** {'Compilación exitosa' if report.build_check.succeeded else f'Falló (código {report.build_check.return_code})'}")
        lines.append("")
        if report.build_check.errors:
            lines.append("### Errores detectados")
            lines.append("")
            for err in report.build_check.errors:
                loc = f"`{err.rel_path}:{err.line}`" if err.rel_path and err.line else f"`{err.category}`"
                lines.append(f"- **[{err.category.upper()}]** {loc}: {err.message}")
                if err.hint:
                    lines.append(f"  - **Pista:** {err.hint}")
                if err.details:
                    lines.append("  ```text")
                    lines.append("  " + err.details.replace("\n", "\n  "))
                    lines.append("  ```")
            lines.append("")
        elif not report.build_check.succeeded and report.build_check.raw_log_excerpt:
            lines.append("### Últimas líneas del log")
            lines.append("")
            lines.append("```text")
            lines.append(report.build_check.raw_log_excerpt)
            lines.append("```")
            lines.append("")

    return "\n".join(lines)


def _render_file_change(ch: FileChange, include_diffs: bool) -> List[str]:
    out: List[str] = []
    out.append(f"### `{ch.rel_path}`")
    out.append("")
    for item in ch.summary:
        out.append(f"- {item}")
    out.append("")
    if include_diffs and ch.diff:
        out.append("<details>")
        out.append("<summary>Ver diff</summary>")
        out.append("")
        out.append("```diff")
        out.append(ch.diff.rstrip("\n"))
        out.append("```")
        out.append("</details>")
        out.append("")
    return out


def write_markdown_report(report: MigrationReport, output_path: Path) -> Path:
    content = render_markdown_report(report)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(content, encoding="utf-8")
    return output_path
