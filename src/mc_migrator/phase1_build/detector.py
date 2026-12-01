from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional


YARN_IMPORT_HINTS = (
    "import net.minecraft.item.",
    "import net.minecraft.block.",
    "import net.minecraft.text.",
    "import net.minecraft.util.Identifier;",
    "import net.minecraft.util.ActionResult;",
    "import net.minecraft.util.Hand;",
    "import net.minecraft.registry.Registries;",
    "import net.minecraft.world.World;",
    "import net.minecraft.entity.player.PlayerEntity;",
)

MOJANG_IMPORT_HINTS = (
    "import net.minecraft.world.item.",
    "import net.minecraft.world.level.block.",
    "import net.minecraft.network.chat.Component;",
    "import net.minecraft.resources.ResourceLocation;",
    "import net.minecraft.resources.Identifier;",
    "import net.minecraft.core.registries.BuiltInRegistries;",
    "import net.minecraft.world.level.Level;",
    "import net.minecraft.world.entity.player.Player;",
)

LEGACY_DATAPACK_RENAMES = {
    "recipes": "recipe",
    "loot_tables": "loot_table",
    "advancements": "advancement",
    "predicates": "predicate",
    "item_modifiers": "item_modifier",
    "functions": "function",
    "structures": "structure",
}

LEGACY_TAG_SUBDIR_RENAMES = {
    "items": "item",
    "blocks": "block",
    "entity_types": "entity_type",
    "fluids": "fluid",
    "game_events": "game_event",
}


@dataclass
class ModProjectInfo:
    root: Path
    loader: str  # "fabric" | "neoforge" | "forge" | "unknown"
    build_file: Optional[Path] = None
    build_dsl: str = "unknown"  # "groovy" | "kotlin" | "unknown"
    gradle_properties: Optional[Path] = None
    libs_versions_toml: Optional[Path] = None
    gradle_wrapper_properties: Optional[Path] = None
    fabric_mod_json: Optional[Path] = None
    neoforge_mods_toml: Optional[Path] = None
    forge_mods_toml: Optional[Path] = None
    mod_id: Optional[str] = None
    mod_name: Optional[str] = None
    mod_version: Optional[str] = None
    mod_description: str = ""
    mod_authors: List[str] = field(default_factory=list)
    mod_license: str = "MIT"
    mod_main_class: Optional[str] = None
    mod_client_class: Optional[str] = None
    detected_mappings: str = "unknown"  # "yarn" | "mojang" | "unknown"
    current_properties: Dict[str, str] = field(default_factory=dict)
    current_gradle_version: Optional[str] = None
    current_depends: Dict[str, str] = field(default_factory=dict)
    java_files: List[Path] = field(default_factory=list)
    mixin_json_files: List[Path] = field(default_factory=list)
    shader_files: List[Path] = field(default_factory=list)
    legacy_datapack_dirs: List[Path] = field(default_factory=list)
    has_gradlew: bool = False


def _parse_simple_properties(path: Path) -> Dict[str, str]:
    props: Dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("!"):
            continue
        match = re.match(r"^([^=:]+?)\s*[=:]\s*(.*)$", line)
        if match:
            props[match.group(1).strip()] = match.group(2).strip()
    return props


def _find_java_files(root: Path) -> List[Path]:
    src_dir = root / "src"
    if not src_dir.exists():
        return []
    files: List[Path] = []
    for path in sorted(src_dir.rglob("*.java")):
        if any(part in {"build", ".gradle", "test"} for part in path.relative_to(root).parts):
            continue
        files.append(path)
    return files


def _find_shader_files(root: Path) -> List[Path]:
    res_dir = root / "src" / "main" / "resources"
    if not res_dir.exists():
        return []
    shaders: List[Path] = []
    for path in sorted(res_dir.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(res_dir).parts
        if path.suffix.lower() in {".vsh", ".fsh", ".glsl"} or "shaders" in rel_parts:
            shaders.append(path)
    return shaders


def _find_legacy_datapack_dirs(root: Path) -> List[Path]:
    data_root = root / "src" / "main" / "resources" / "data"
    if not data_root.exists():
        return []
    found: List[Path] = []
    for ns_dir in sorted(data_root.iterdir()):
        if not ns_dir.is_dir():
            continue
        for old_name in LEGACY_DATAPACK_RENAMES:
            candidate = ns_dir / old_name
            if candidate.is_dir():
                found.append(candidate)
        tags_dir = ns_dir / "tags"
        if tags_dir.is_dir():
            for old_tag in LEGACY_TAG_SUBDIR_RENAMES:
                candidate = tags_dir / old_tag
                if candidate.is_dir():
                    found.append(candidate)
    return found


def _detect_mappings(
    props: Dict[str, str],
    build_text: str,
    java_files: List[Path],
) -> str:
    if "yarn_mappings" in props or "net.fabricmc:yarn" in build_text:
        return "yarn"
    if "officialMojangMappings" in build_text:
        return "mojang"

    yarn_score = 0
    mojang_score = 0
    for jf in java_files[:40]:
        try:
            text = jf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for hint in YARN_IMPORT_HINTS:
            if hint in text:
                yarn_score += 1
        for hint in MOJANG_IMPORT_HINTS:
            if hint in text:
                mojang_score += 1

    if yarn_score > mojang_score and yarn_score > 0:
        return "yarn"
    if mojang_score > 0:
        return "mojang"
    return "unknown"


def _parse_mods_toml_metadata(toml_path: Path, info: ModProjectInfo, res_dir: Path) -> None:
    """Extrae metadatos clave de `mods.toml` o `neoforge.mods.toml` sin depender de tomllib (Python 3.9+)."""
    text = toml_path.read_text(encoding="utf-8", errors="replace")

    def _find_str(key: str) -> Optional[str]:
        m = re.search(rf'^\s*{re.escape(key)}\s*=\s*"([^"]*)"', text, flags=re.MULTILINE)
        return m.group(1).strip() if m else None

    # Extraer dentro del bloque [[mods]] si existe
    mods_block = text
    m_mods = re.search(r"\[\[mods\]\]([\s\S]*?)(?=\n\[\[|\Z)", text)
    if m_mods:
        mods_block = m_mods.group(1)

    def _find_in_mods(key: str) -> Optional[str]:
        m = re.search(rf'^\s*{re.escape(key)}\s*=\s*"([^"]*)"', mods_block, flags=re.MULTILINE)
        return m.group(1).strip() if m else None

    info.mod_id = _find_in_mods("modId") or _find_str("modId")
    info.mod_name = _find_in_mods("displayName") or info.mod_id
    info.mod_version = _find_in_mods("version") or "${file.jarVersion}"
    lic = _find_str("license")
    if lic:
        info.mod_license = lic
    authors_raw = _find_in_mods("authors")
    if authors_raw:
        info.mod_authors = [a.strip() for a in authors_raw.split(",") if a.strip()]

    # Descripción (puede ser multilínea '''...''')
    desc_multi = re.search(r"description\s*=\s*'''([\s\S]*?)'''", mods_block)
    if desc_multi:
        info.mod_description = desc_multi.group(1).strip()
    else:
        desc_single = _find_in_mods("description")
        if desc_single:
            info.mod_description = desc_single

    # Mixins declarados con [[mixins]] config="..."
    for mm in re.finditer(r'^\s*config\s*=\s*"([^"]+\.json)"', text, flags=re.MULTILINE):
        cfg_path = res_dir / mm.group(1).strip()
        if cfg_path.exists() and cfg_path not in info.mixin_json_files:
            info.mixin_json_files.append(cfg_path)

    # Extraer dependencia minecraft si aparece
    mc_dep = re.search(
        r'modId\s*=\s*"minecraft"[\s\S]{0,200}?versionRange\s*=\s*"([^"]+)"',
        text,
    )
    if mc_dep:
        info.current_depends["minecraft"] = mc_dep.group(1).strip()


def _find_at_mod_main_class(java_files: List[Path]) -> Optional[str]:
    """Localiza el FQN de la clase anotada con `@Mod(...)` en proyectos Forge/NeoForge."""
    for jf in java_files:
        try:
            text = jf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "@Mod" not in text:
            continue
        pkg_m = re.search(r"^\s*package\s+([A-Za-z0-9_.]+)\s*;", text, flags=re.MULTILINE)
        cls_m = re.search(r"@Mod\s*\([^)]*\)[\s\S]{0,200}?\bclass\s+([A-Za-z_][A-Za-z0-9_]*)", text)
        if cls_m:
            cls_name = cls_m.group(1)
            return f"{pkg_m.group(1)}.{cls_name}" if pkg_m else cls_name
    return None


def detect_project(project_dir: Path) -> ModProjectInfo:
    """Inspecciona un proyecto de mod (Fabric, NeoForge o Forge) y extrae su estructura y metadatos."""
    root = project_dir.resolve()
    info = ModProjectInfo(root=root, loader="unknown")

    # Archivos Gradle
    groovy_build = root / "build.gradle"
    kotlin_build = root / "build.gradle.kts"
    if groovy_build.exists():
        info.build_file = groovy_build
        info.build_dsl = "groovy"
    elif kotlin_build.exists():
        info.build_file = kotlin_build
        info.build_dsl = "kotlin"

    props_file = root / "gradle.properties"
    if props_file.exists():
        info.gradle_properties = props_file
        info.current_properties = _parse_simple_properties(props_file)

    toml_file = root / "gradle" / "libs.versions.toml"
    if toml_file.exists():
        info.libs_versions_toml = toml_file

    wrapper_file = root / "gradle" / "wrapper" / "gradle-wrapper.properties"
    if wrapper_file.exists():
        info.gradle_wrapper_properties = wrapper_file
        wrapper_text = wrapper_file.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"gradle-([0-9]+\.[0-9]+(?:\.[0-9]+)?)-", wrapper_text)
        if m:
            info.current_gradle_version = m.group(1)

    info.has_gradlew = (root / "gradlew").exists() or (root / "gradlew.bat").exists()

    # Metadatos Fabric / NeoForge / Forge
    res_dir = root / "src" / "main" / "resources"
    fmj = res_dir / "fabric.mod.json"
    neoforge_toml = res_dir / "META-INF" / "neoforge.mods.toml"
    forge_toml = res_dir / "META-INF" / "mods.toml"
    build_text = info.build_file.read_text(encoding="utf-8", errors="replace") if info.build_file else ""

    if fmj.exists():
        info.fabric_mod_json = fmj
        info.loader = "fabric"
        try:
            data = json.loads(fmj.read_text(encoding="utf-8"))
            info.mod_id = data.get("id")
            info.mod_name = data.get("name") or info.mod_id
            info.mod_version = str(data.get("version", ""))
            info.mod_description = str(data.get("description", ""))
            lic = data.get("license")
            if isinstance(lic, str) and lic.strip():
                info.mod_license = lic.strip()
            authors = data.get("authors", [])
            if isinstance(authors, list):
                info.mod_authors = [
                    (a if isinstance(a, str) else a.get("name", ""))
                    for a in authors
                    if isinstance(a, (str, dict))
                ]
                info.mod_authors = [a for a in info.mod_authors if a]
            entrypoints = data.get("entrypoints", {})
            if isinstance(entrypoints, dict):
                main_eps = entrypoints.get("main", [])
                if isinstance(main_eps, list) and main_eps:
                    ep0 = main_eps[0]
                    info.mod_main_class = ep0 if isinstance(ep0, str) else ep0.get("value")
                client_eps = entrypoints.get("client", [])
                if isinstance(client_eps, list) and client_eps:
                    cep0 = client_eps[0]
                    info.mod_client_class = cep0 if isinstance(cep0, str) else cep0.get("value")
            depends = data.get("depends", {})
            if isinstance(depends, dict):
                info.current_depends = {str(k): str(v) for k, v in depends.items()}
            mixins = data.get("mixins", [])
            if isinstance(mixins, list):
                for entry in mixins:
                    cfg_name = entry if isinstance(entry, str) else entry.get("config") if isinstance(entry, dict) else None
                    if cfg_name:
                        cfg_path = res_dir / cfg_name
                        if cfg_path.exists():
                            info.mixin_json_files.append(cfg_path)
        except json.JSONDecodeError:
            pass
    elif neoforge_toml.exists():
        info.neoforge_mods_toml = neoforge_toml
        info.loader = "neoforge"
        _parse_mods_toml_metadata(neoforge_toml, info, res_dir)
    elif forge_toml.exists():
        toml_text = forge_toml.read_text(encoding="utf-8", errors="replace")
        if 'modId="neoforge"' in toml_text or 'modId = "neoforge"' in toml_text or "net.neoforged" in build_text:
            info.neoforge_mods_toml = forge_toml
            info.loader = "neoforge"
        else:
            info.forge_mods_toml = forge_toml
            info.loader = "forge"
        _parse_mods_toml_metadata(forge_toml, info, res_dir)
    elif "fabric-loom" in build_text or "fabricmc" in build_text:
        info.loader = "fabric"
    elif "net.neoforged" in build_text:
        info.loader = "neoforge"
    elif "net.minecraftforge" in build_text:
        info.loader = "forge"

    # Buscar otros *.mixins.json que pudieran existir en resources
    if res_dir.exists():
        for mf in sorted(res_dir.glob("*mixins*.json")):
            if mf not in info.mixin_json_files:
                info.mixin_json_files.append(mf)

    info.java_files = _find_java_files(root)
    info.shader_files = _find_shader_files(root)
    info.legacy_datapack_dirs = _find_legacy_datapack_dirs(root)
    if info.loader in ("forge", "neoforge"):
        if not info.mod_main_class:
            info.mod_main_class = _find_at_mod_main_class(info.java_files)
        info.detected_mappings = "mojang"
    else:
        info.detected_mappings = _detect_mappings(info.current_properties, build_text, info.java_files)
        if not info.mod_client_class:
            for jf in info.java_files:
                try:
                    t = jf.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if "ClientModInitializer" in t:
                    pkg_m = re.search(r"^\s*package\s+([A-Za-z0-9_.]+)\s*;", t, flags=re.MULTILINE)
                    cls_m = re.search(r"\bclass\s+([A-Za-z_][A-Za-z0-9_]*)\b[^{]*ClientModInitializer", t)
                    if cls_m:
                        info.mod_client_class = f"{pkg_m.group(1)}.{cls_m.group(1)}" if pkg_m else cls_m.group(1)
                        break
    return info
