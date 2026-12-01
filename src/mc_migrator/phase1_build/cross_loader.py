from __future__ import annotations

import json
import re
from pathlib import Path
from typing import List, Optional, Tuple

from mc_migrator.config import TargetProfile
from mc_migrator.phase1_build.detector import ModProjectInfo
from mc_migrator.platform_utils import to_posix_rel, write_utf8_text
from mc_migrator.reporting.models import FileChange, ManualReviewItem, make_unified_diff
from mc_migrator.versioning import V_1_20_5


def _render_fabric_mod_json(project: ModProjectInfo, profile: TargetProfile) -> str:
    mod_id = project.mod_id or re.sub(r"[^a-z0-9_-]", "", project.root.name.lower()) or "migratedmod"
    entrypoints = {}
    if project.mod_main_class:
        entrypoints["main"] = [project.mod_main_class]
    if project.mod_client_class:
        entrypoints["client"] = [project.mod_client_class]

    mixins = [m.name for m in project.mixin_json_files]
    payload: dict = {
        "schemaVersion": 1,
        "id": mod_id,
        "version": "${version}",
        "name": project.mod_name or mod_id,
        "description": project.mod_description or "Migrated to Fabric with MC-Mods-Translator",
        "authors": project.mod_authors or ["Unknown"],
        "license": project.mod_license or "MIT",
        "environment": "*",
        "entrypoints": entrypoints,
        "mixins": mixins,
        "depends": {
            "fabricloader": profile.fabric_mod_json.fabricloader,
            "minecraft": profile.fabric_mod_json.minecraft,
            "java": profile.fabric_mod_json.java,
            "fabric-api": profile.fabric_mod_json.fabric_api,
        },
    }
    icon_rel = f"assets/{mod_id}/icon.png"
    if (project.root / "src" / "main" / "resources" / icon_rel).exists():
        payload["icon"] = icon_rel
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _render_neoforge_mods_toml(project: ModProjectInfo, profile: TargetProfile) -> str:
    mod_id = project.mod_id or re.sub(r"[^a-z0-9_-]", "", project.root.name.lower()) or "migratedmod"
    display_name = (project.mod_name or mod_id).replace('"', '\\"')
    authors = ", ".join(project.mod_authors) if project.mod_authors else "Unknown"
    desc = project.mod_description or "Migrated to NeoForge with MC-Mods-Translator"
    nf_ver = profile.neoforge_version or profile.loader_version
    nf_major = nf_ver.split(".", 1)[0]
    mc_ver = profile.minecraft_version

    lines = [
        'modLoader="javafml"',
        f'loaderVersion="{profile.neoforge_loader_range}"',
        f'license="{project.mod_license or "MIT"}"',
        "",
        "[[mods]]",
        f'modId="{mod_id}"',
        'version="${mod_version}"',
        f'displayName="{display_name}"',
        f'authors="{authors}"',
        "description='''",
        desc,
        "'''",
        "",
    ]
    for mixin_file in project.mixin_json_files:
        lines.extend([
            "[[mixins]]",
            f'config="{mixin_file.name}"',
            "",
        ])

    lines.extend([
        f"[[dependencies.{mod_id}]]",
        'modId="neoforge"',
        'type="required"',
        f'versionRange="[{nf_major},)"',
        'ordering="NONE"',
        'side="BOTH"',
        "",
        f"[[dependencies.{mod_id}]]",
        'modId="minecraft"',
        'type="required"',
        f'versionRange="[{mc_ver},)"',
        'ordering="NONE"',
        'side="BOTH"',
        "",
    ])
    return "\n".join(lines)


def _render_fabric_build_gradle(project: ModProjectInfo, profile: TargetProfile) -> str:
    mod_id = project.mod_id or "migratedmod"
    java_ver = profile.java_version
    if profile.unobfuscated:
        deps_block = (
            '    minecraft "com.mojang:minecraft:${project.minecraft_version}"\n'
            '    implementation "net.fabricmc:fabric-loader:${project.loader_version}"\n'
            '    implementation "net.fabricmc.fabric-api:fabric-api:${project.fabric_version}"'
        )
    else:
        deps_block = (
            '    minecraft "com.mojang:minecraft:${project.minecraft_version}"\n'
            '    mappings loom.officialMojangMappings()\n'
            '    modImplementation "net.fabricmc:fabric-loader:${project.loader_version}"\n'
            '    modImplementation "net.fabricmc.fabric-api:fabric-api:${project.fabric_version}"'
        )

    return (
        f"// Generado por MC-Mods-Translator (conversión {project.loader} -> fabric {profile.minecraft_version})\n"
        "plugins {\n"
        f"    id '{profile.loom_plugin_id}' version '{profile.loom_version}'\n"
        "    id 'maven-publish'\n"
        "}\n\n"
        "version = project.mod_version\n"
        "group = project.maven_group\n\n"
        "base {\n"
        f"    archivesName = project.findProperty('archives_base_name') ?: '{mod_id}'\n"
        "}\n\n"
        "dependencies {\n"
        f"{deps_block}\n"
        "}\n\n"
        "processResources {\n"
        '    inputs.property "version", project.version\n'
        '    filesMatching("fabric.mod.json") {\n'
        '        expand "version": project.version\n'
        "    }\n"
        "}\n\n"
        "tasks.withType(JavaCompile).configureEach {\n"
        f"    it.options.release = {java_ver}\n"
        "}\n\n"
        "java {\n"
        "    withSourcesJar()\n"
        f"    sourceCompatibility = JavaVersion.VERSION_{java_ver}\n"
        f"    targetCompatibility = JavaVersion.VERSION_{java_ver}\n"
        "}\n"
    )


def _render_neoforge_build_gradle(project: ModProjectInfo, profile: TargetProfile) -> str:
    mod_id = project.mod_id or "migratedmod"
    java_ver = profile.java_version
    moddev_ver = profile.neoforge_moddev_version or "2.0.80"
    nf_ver = profile.neoforge_version or profile.loader_version

    return (
        f"// Generado por MC-Mods-Translator (conversión {project.loader} -> neoforge {profile.minecraft_version})\n"
        "plugins {\n"
        "    id 'java-library'\n"
        "    id 'maven-publish'\n"
        f"    id 'net.neoforged.moddev' version '{moddev_ver}'\n"
        "}\n\n"
        "version = project.mod_version\n"
        "group = project.maven_group\n\n"
        "base {\n"
        f"    archivesName = project.findProperty('archives_base_name') ?: '{mod_id}'\n"
        "}\n\n"
        "java.toolchain.languageVersion = JavaLanguageVersion.of("
        f"{java_ver})\n\n"
        "neoForge {\n"
        f"    version = project.findProperty('neo_version') ?: '{nf_ver}'\n"
        "    runs {\n"
        "        client { client() }\n"
        "        server { server() }\n"
        "    }\n"
        "    mods {\n"
        f"        \"${{project.findProperty('mod_id') ?: '{mod_id}'}}\" {{\n"
        "            sourceSet(sourceSets.main)\n"
        "        }\n"
        "    }\n"
        "}\n\n"
        "tasks.withType(JavaCompile).configureEach {\n"
        '    options.encoding = "UTF-8"\n'
        f"    options.release = {java_ver}\n"
        "}\n"
    )


def _render_cross_loader_gradle_properties(
    project: ModProjectInfo,
    profile: TargetProfile,
) -> str:
    props = project.current_properties
    mod_id = project.mod_id or props.get("mod_id") or props.get("archives_base_name") or "migratedmod"
    mod_ver = props.get("mod_version") or "1.0.0"
    maven_group = props.get("maven_group") or props.get("mod_group_id") or f"com.example.{mod_id}"
    jvm_args = props.get("org.gradle.jvmargs") or "-Xmx2G"

    if profile.loader == "fabric":
        lines = [
            f"org.gradle.jvmargs={jvm_args}",
            "",
            f"# Fabric {profile.minecraft_version} (generado por MC-Mods-Translator)",
            f"minecraft_version={profile.minecraft_version}",
            f"loader_version={profile.loader_version}",
            f"fabric_version={profile.fabric_api_version}",
        ]
        if not profile.unobfuscated and profile.yarn_mappings:
            lines.append(f"# yarn_mappings={profile.yarn_mappings} (se usa officialMojangMappings para compatibilidad)")
        lines.extend([
            "",
            "# Mod Properties",
            f"mod_id={mod_id}",
            f"mod_version={mod_ver}",
            f"maven_group={maven_group}",
            f"archives_base_name={mod_id}",
            "",
        ])
        return "\n".join(lines)

    # NeoForge
    nf_ver = profile.neoforge_version or profile.loader_version
    return "\n".join([
        f"org.gradle.jvmargs={jvm_args}",
        "",
        f"# NeoForge {profile.minecraft_version} (generado por MC-Mods-Translator)",
        f"minecraft_version={profile.minecraft_version}",
        f"neo_version={nf_ver}",
        "",
        "# Mod Properties",
        f"mod_id={mod_id}",
        f"mod_version={mod_ver}",
        f"maven_group={maven_group}",
        f"archives_base_name={mod_id}",
        "",
    ])


def _render_settings_gradle_for_loader(loader: str) -> str:
    if loader == "fabric":
        return (
            "pluginManagement {\n"
            "    repositories {\n"
            '        maven { name = "Fabric"; url = "https://maven.fabricmc.net/" }\n'
            "        mavenCentral()\n"
            "        gradlePluginPortal()\n"
            "    }\n"
            "}\n"
        )
    return (
        "pluginManagement {\n"
        "    repositories {\n"
        "        mavenLocal()\n"
        "        gradlePluginPortal()\n"
        '        maven { url = "https://maven.neoforged.net/releases" }\n'
        "    }\n"
        "}\n"
    )


def run_cross_loader_phase1(
    project: ModProjectInfo,
    profile: TargetProfile,
    dry_run: bool = False,
) -> Tuple[List[FileChange], List[ManualReviewItem]]:
    """Convierte build.gradle, gradle.properties, settings.gradle y metadatos entre Fabric y Forge/NeoForge."""
    changes: List[FileChange] = []
    reviews: List[ManualReviewItem] = []
    res_dir = project.root / "src" / "main" / "resources"

    # 1. Metadatos del mod
    if profile.loader == "fabric":
        fmj_path = res_dir / "fabric.mod.json"
        old_fmj = fmj_path.read_text(encoding="utf-8") if fmj_path.exists() else ""
        new_fmj = _render_fabric_mod_json(project, profile)
        rel_fmj = to_posix_rel(fmj_path, project.root)
        if not dry_run:
            write_utf8_text(fmj_path, new_fmj)
        changes.append(
            FileChange(
                phase="phase1",
                rel_path=rel_fmj,
                summary=[
                    f"Generado `fabric.mod.json` desde metadatos `{project.loader}` (id=`{project.mod_id}`, MC `{profile.minecraft_version}`)"
                ],
                diff=make_unified_diff(old_fmj, new_fmj, rel_fmj),
                applied=not dry_run,
            )
        )
        if not project.mod_main_class:
            reviews.append(
                ManualReviewItem(
                    severity="warning",
                    category="cross-loader-entrypoint",
                    rel_path=rel_fmj,
                    line=None,
                    rule_id="cross-missing-entrypoint",
                    reason="No se detectó automáticamente la clase `@Mod` para rellenar `entrypoints.main` en `fabric.mod.json`.",
                    suggestion="Añade manualmente tu clase `ModInitializer` en `entrypoints.main`.",
                )
            )
        # Retirar mods.toml / neoforge.mods.toml en la copia convertida a Fabric
        for old_toml in (project.forge_mods_toml, project.neoforge_mods_toml):
            if old_toml and old_toml.exists():
                old_rel = to_posix_rel(old_toml, project.root)
                if not dry_run:
                    old_toml.unlink()
                changes.append(
                    FileChange(
                        phase="phase1",
                        rel_path=old_rel,
                        summary=[f"Eliminado archivo `{old_toml.name}` (reemplazado por `fabric.mod.json`)"],
                        applied=not dry_run,
                    )
                )
    else:
        # Destino NeoForge
        toml_name = "neoforge.mods.toml" if profile.mc_version_obj >= V_1_20_5 else "mods.toml"
        toml_path = res_dir / "META-INF" / toml_name
        old_toml_txt = toml_path.read_text(encoding="utf-8") if toml_path.exists() else ""
        new_toml_txt = _render_neoforge_mods_toml(project, profile)
        rel_toml = to_posix_rel(toml_path, project.root)
        if not dry_run:
            write_utf8_text(toml_path, new_toml_txt)
        changes.append(
            FileChange(
                phase="phase1",
                rel_path=rel_toml,
                summary=[
                    f"Generado/actualizado `META-INF/{toml_name}` para NeoForge `{profile.neoforge_version}` (MC `{profile.minecraft_version}`)"
                ],
                diff=make_unified_diff(old_toml_txt, new_toml_txt, rel_toml),
                applied=not dry_run,
            )
        )
        # Si venimos de Fabric, retirar fabric.mod.json en la copia NeoForge
        if project.loader == "fabric" and project.fabric_mod_json and project.fabric_mod_json.exists():
            old_rel = to_posix_rel(project.fabric_mod_json, project.root)
            if not dry_run:
                project.fabric_mod_json.unlink()
            changes.append(
                FileChange(
                    phase="phase1",
                    rel_path=old_rel,
                    summary=["Eliminado `fabric.mod.json` (reemplazado por `META-INF/neoforge.mods.toml`)"],
                    applied=not dry_run,
                )
            )
        # Si venimos de Forge 1.20.x con mods.toml y destino >= 1.20.5, retirar el mods.toml antiguo
        if (
            project.forge_mods_toml
            and project.forge_mods_toml.exists()
            and project.forge_mods_toml.resolve() != toml_path.resolve()
        ):
            old_rel = to_posix_rel(project.forge_mods_toml, project.root)
            if not dry_run:
                project.forge_mods_toml.unlink()
            changes.append(
                FileChange(
                    phase="phase1",
                    rel_path=old_rel,
                    summary=[f"Migrado `META-INF/mods.toml` → `META-INF/{toml_name}`"],
                    applied=not dry_run,
                )
            )

    # 2. build.gradle (guardar respaldo del original si existía y escribir el build del nuevo loader)
    build_target = project.root / "build.gradle"
    old_build = project.build_file.read_text(encoding="utf-8", errors="replace") if (project.build_file and project.build_file.exists()) else ""
    new_build = (
        _render_fabric_build_gradle(project, profile)
        if profile.loader == "fabric"
        else _render_neoforge_build_gradle(project, profile)
    )
    if old_build and not dry_run:
        backup_path = project.root / f"{project.build_file.name}.pre-loader-migration.bak"
        write_utf8_text(backup_path, old_build)
    if not dry_run:
        write_utf8_text(build_target, new_build)

    rel_build = to_posix_rel(build_target, project.root)
    changes.append(
        FileChange(
            phase="phase1",
            rel_path=rel_build,
            summary=[
                f"Generado `build.gradle` para `{profile.loader}` (MC `{profile.minecraft_version}`, Java `{profile.java_version}`)",
                "Copia de seguridad del build anterior guardada como `.pre-loader-migration.bak`",
            ],
            diff=make_unified_diff(old_build, new_build, rel_build),
            applied=not dry_run,
        )
    )
    reviews.append(
        ManualReviewItem(
            severity="info",
            category="cross-loader-build",
            rel_path=rel_build,
            line=None,
            rule_id="cross-loader-build-dependencies",
            reason=f"Se generó un `build.gradle` limpio para `{profile.loader}`. Si el mod tenía librerías de terceros (GeckoLib, Cloth Config, JEI, etc.), revísalas desde `.pre-loader-migration.bak`.",
            suggestion="Trasladar dependencias de terceros compatibles con el nuevo loader.",
        )
    )

    # 3. gradle.properties
    props_path = project.root / "gradle.properties"
    old_props = props_path.read_text(encoding="utf-8", errors="replace") if props_path.exists() else ""
    new_props = _render_cross_loader_gradle_properties(project, profile)
    rel_props = to_posix_rel(props_path, project.root)
    if not dry_run:
        write_utf8_text(props_path, new_props)
    changes.append(
        FileChange(
            phase="phase1",
            rel_path=rel_props,
            summary=[f"Actualizado `gradle.properties` para `{profile.loader}` `{profile.minecraft_version}`"],
            diff=make_unified_diff(old_props, new_props, rel_props),
            applied=not dry_run,
        )
    )

    # 4. settings.gradle (asegurar repositorio de plugins de Fabric o NeoForge)
    settings_path = project.root / "settings.gradle"
    if not settings_path.exists() and not (project.root / "settings.gradle.kts").exists():
        new_settings = _render_settings_gradle_for_loader(profile.loader)
        rel_settings = to_posix_rel(settings_path, project.root)
        if not dry_run:
            write_utf8_text(settings_path, new_settings)
        changes.append(
            FileChange(
                phase="phase1",
                rel_path=rel_settings,
                summary=[f"Generado `settings.gradle` con repositorio de plugins `{profile.loader}`"],
                diff=make_unified_diff("", new_settings, rel_settings),
                applied=not dry_run,
            )
        )

    return changes, reviews
