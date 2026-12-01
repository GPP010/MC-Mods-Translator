from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional, Tuple

from mc_migrator.config import TargetProfile
from mc_migrator.platform_utils import to_posix_rel
from mc_migrator.reporting.models import FileChange, ManualReviewItem, make_unified_diff


MOD_CONFIG_MAP = {
    "modImplementation": "implementation",
    "modApi": "api",
    "modCompileOnly": "compileOnly",
    "modRuntimeOnly": "runtimeOnly",
    "modLocalRuntime": "localRuntime",
}


def update_gradle_build(
    path: Path,
    root: Path,
    profile: TargetProfile,
    dry_run: bool = False,
) -> Tuple[Optional[FileChange], List[ManualReviewItem]]:
    """Actualiza build.gradle o build.gradle.kts para Fabric Loom y Java de MC 26.3."""
    original = path.read_text(encoding="utf-8")
    updated = original
    summary: List[str] = []
    reviews: List[ManualReviewItem] = []
    rel_path = to_posix_rel(path, root)
    java_ver = profile.java_version

    # 1. Plugin Fabric Loom (Groovy & Kotlin DSL)
    # Soporta: id 'fabric-loom' version '1.7-SNAPSHOT', id("net.fabricmc.fabric-loom-remap") version "1.14.0", etc.
    loom_plugin_patterns = [
        # Groovy: id 'fabric-loom' version '...' o id "net.fabricmc.fabric-loom" version "..."
        re.compile(
            r"""(id\s*['"])((?:net\.fabricmc\.)?fabric-loom(?:-remap)?)(['"]\s+version\s+['"])([^'"]+)(['"])"""
        ),
        # Kotlin DSL: id("fabric-loom") version "..."
        re.compile(
            r"""(id\s*\(\s*["'])((?:net\.fabricmc\.)?fabric-loom(?:-remap)?)(["']\s*\)\s+version\s+["'])([^"']+)(["'])"""
        ),
    ]
    for pat in loom_plugin_patterns:
        def _repl_loom(m: re.Match) -> str:
            old_id, old_ver = m.group(2), m.group(4)
            new_id = profile.loom_plugin_id
            new_ver = profile.loom_version
            if old_id != new_id or old_ver != new_ver:
                summary.append(f"Plugin Loom: `{old_id}:{old_ver}` → `{new_id}:{new_ver}`")
            return f"{m.group(1)}{new_id}{m.group(3)}{new_ver}{m.group(5)}"

        updated = pat.sub(_repl_loom, updated)

    # También soportar loom definido con versión vía variable: id 'fabric-loom' version loom_version
    loom_var_re = re.compile(
        r"""(id\s*\(?\s*['"])((?:net\.fabricmc\.)?fabric-loom-remap|fabric-loom)(['"]\s*\)?\s+version\s+[A-Za-z_])"""
    )
    def _repl_loom_id_only(m: re.Match) -> str:
        old_id = m.group(2)
        if old_id != profile.loom_plugin_id:
            summary.append(f"Plugin Loom ID: `{old_id}` → `{profile.loom_plugin_id}`")
            return f"{m.group(1)}{profile.loom_plugin_id}{m.group(3)}"
        return m.group(0)
    updated = loom_var_re.sub(_repl_loom_id_only, updated)

    # 2. Versión de Java (JavaVersion.VERSION_XX, options.release, JavaLanguageVersion.of)
    java_version_re = re.compile(r"\bJavaVersion\.VERSION_(?:1_)?(\d+)\b")
    def _repl_java_enum(m: re.Match) -> str:
        if int(m.group(1)) != java_ver:
            summary.append(f"`JavaVersion.VERSION_{m.group(1)}` → `JavaVersion.VERSION_{java_ver}`")
            return f"JavaVersion.VERSION_{java_ver}"
        return m.group(0)
    updated = java_version_re.sub(_repl_java_enum, updated)

    release_assign_re = re.compile(r"(options\.release\s*=\s*)(\d+)")
    def _repl_release_assign(m: re.Match) -> str:
        if int(m.group(2)) != java_ver:
            summary.append(f"`options.release = {m.group(2)}` → `{java_ver}`")
            return f"{m.group(1)}{java_ver}"
        return m.group(0)
    updated = release_assign_re.sub(_repl_release_assign, updated)

    release_set_re = re.compile(r"(options\.release\.set\s*\(\s*)(\d+)(\s*\))")
    def _repl_release_set(m: re.Match) -> str:
        if int(m.group(2)) != java_ver:
            summary.append(f"`options.release.set({m.group(2)})` → `{java_ver}`")
            return f"{m.group(1)}{java_ver}{m.group(3)}"
        return m.group(0)
    updated = release_set_re.sub(_repl_release_set, updated)

    toolchain_re = re.compile(r"(JavaLanguageVersion\.of\s*\(\s*)(\d+)(\s*\))")
    def _repl_toolchain(m: re.Match) -> str:
        if int(m.group(2)) != java_ver:
            summary.append(f"`JavaLanguageVersion.of({m.group(2)})` → `{java_ver}`")
            return f"{m.group(1)}{java_ver}{m.group(3)}"
        return m.group(0)
    updated = toolchain_re.sub(_repl_toolchain, updated)

    # 3. Comentar línea `mappings ...` (en MC 26.1+ ya no hay ofuscación ni Yarn)
    if profile.unobfuscated:
        mappings_line_re = re.compile(
            r"""^([ \t]*)(mappings(?:\s*\(|\s+)(?:[^\n]*?(?:yarn|officialMojangMappings|layered|parchment|intermediary)[^\n]*))$""",
            flags=re.MULTILINE,
        )
        def _comment_mappings(m: re.Match) -> str:
            indent, stmt = m.group(1), m.group(2).strip()
            summary.append(f"Comentada declaración `mappings` obsoleta (`{stmt[:60]}`)")
            return (
                f"{indent}// [mc-migrate] MC {profile.minecraft_version} es desofuscado nativamente "
                f"(sin bloque mappings): {stmt}"
            )
        updated = mappings_line_re.sub(_comment_mappings, updated)

    # 4. Migrar configuraciones `modImplementation` -> `implementation`, etc. (Loom 1.15+/1.17 unobfuscated)
    if profile.migrate_mod_configurations:
        migrated_configs: List[str] = []
        for old_cfg, new_cfg in MOD_CONFIG_MAP.items():
            cfg_re = re.compile(rf"^([ \t]*){old_cfg}(\s|\()", flags=re.MULTILINE)
            if cfg_re.search(updated):
                updated = cfg_re.sub(rf"\1{new_cfg}\2", updated)
                migrated_configs.append(f"`{old_cfg}` → `{new_cfg}`")
        if migrated_configs:
            summary.append("Configuraciones Loom sin remapping: " + ", ".join(migrated_configs))

    # 5. Revisar referencias a remapJar / remapSourcesJar solo en MC desofuscado (26.1+)
    if profile.unobfuscated:
        for idx, line in enumerate(updated.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("//"):
                continue
            if re.search(r"\b(remapJar|remapSourcesJar)\b", line):
                reviews.append(
                    ManualReviewItem(
                        severity="warning",
                        category="gradle-loom",
                        rel_path=rel_path,
                        line=idx,
                        rule_id="phase1-remap-jar-task",
                        reason=(
                            f"Se detectó referencia a tarea legacy de remapping (`{stripped[:80]}`). "
                            f"En Loom {profile.loom_version} + MC {profile.minecraft_version} desofuscado se usa `jar` estándar."
                        ),
                        suggestion="Sustituir la configuración de `remapJar` por `jar` si el build falla.",
                        snippet=stripped,
                    )
                )

    if updated == original:
        return None, reviews

    # Deduplicar entradas repetidas del summary manteniendo orden
    dedup_summary = list(dict.fromkeys(summary))

    if not dry_run:
        path.write_text(updated, encoding="utf-8")

    return (
        FileChange(
            phase="phase1",
            rel_path=rel_path,
            summary=dedup_summary,
            diff=make_unified_diff(original, updated, rel_path),
            applied=not dry_run,
        ),
        reviews,
    )
