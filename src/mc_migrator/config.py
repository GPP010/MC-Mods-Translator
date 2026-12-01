from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import yaml

from mc_migrator.versioning import (
    McVersion,
    V_1_20_5,
    V_1_21,
    V_26_1,
    ensure_supported_target,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PROFILE_PATH = REPO_ROOT / "profiles" / "fabric-26.3.yaml"
VERSIONS_CATALOG_PATH = REPO_ROOT / "profiles" / "fabric-versions.yaml"
NEOFORGE_CATALOG_PATH = REPO_ROOT / "profiles" / "neoforge-versions.yaml"


@dataclass
class FabricModJsonConfig:
    minecraft: str
    fabricloader: str
    fabric_api: str
    java: str


@dataclass
class VersionCatalogEntry:
    minecraft_version: str
    label: str
    java_version: int
    gradle_version: str
    loom_version: str
    loom_plugin_id: str
    loader_version: str
    fabric_api_version: str
    unobfuscated: bool
    yarn_mappings: Optional[str] = None
    pack_formats: Dict[str, int] = field(default_factory=dict)


@dataclass
class TargetProfile:
    profile_id: str
    loader: str
    minecraft_version: str
    display_name: str
    java_version: int
    gradle_version: str
    gradle_distribution_url: str
    loom_version: str
    loom_plugin_id: str
    loader_version: str
    fabric_api_version: str
    unobfuscated: bool
    drop_yarn_mappings: bool
    migrate_mod_configurations: bool
    fabric_mod_json: FabricModJsonConfig
    mixin_compatibility_level: str
    yarn_mappings: Optional[str] = None
    neoforge_version: Optional[str] = None
    neoforge_moddev_version: Optional[str] = None
    neoforge_loader_range: str = "[4,)"
    pack_formats: Dict[str, int] = field(default_factory=dict)
    rule_directories: List[Path] = field(default_factory=list)
    rule_sets_common: List[Path] = field(default_factory=list)
    rule_sets_yarn_only: List[Path] = field(default_factory=list)
    source_path: Optional[Path] = None
    synthesized: bool = False

    @property
    def mc_version_obj(self) -> McVersion:
        return McVersion.parse(self.minecraft_version)

    @property
    def uses_singular_datapack_dirs(self) -> bool:
        return self.mc_version_obj >= V_1_21

    @property
    def uses_data_components(self) -> bool:
        return self.mc_version_obj >= V_1_20_5

    def resolve_rule_paths(self, mappings_mode: str, extra_rules: Optional[List[Path]] = None) -> List[Path]:
        """Devuelve la lista ordenada de archivos de reglas candidatas (filtradas luego por versión y mappings)."""
        paths: List[Path] = []
        if self.rule_directories:
            for rdir in self.rule_directories:
                if rdir.is_dir():
                    paths.extend(sorted(rdir.glob("*.yaml")))
                    paths.extend(sorted(rdir.glob("*.yml")))
        else:
            if mappings_mode == "yarn":
                paths.extend(self.rule_sets_yarn_only)
            paths.extend(self.rule_sets_common)

        if extra_rules:
            for item in extra_rules:
                p = Path(item).resolve()
                if p.is_dir():
                    paths.extend(sorted(p.glob("*.yaml")))
                    paths.extend(sorted(p.glob("*.yml")))
                else:
                    paths.append(p)

        seen = set()
        unique: List[Path] = []
        for p in paths:
            if p not in seen:
                seen.add(p)
                unique.append(p)
        return unique


def _load_raw_catalog() -> dict:
    with VERSIONS_CATALOG_PATH.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def list_catalog_versions() -> List[VersionCatalogEntry]:
    """Devuelve todas las versiones del catálogo ordenadas ascendentemente desde 1.20.2."""
    raw = _load_raw_catalog()
    entries: List[VersionCatalogEntry] = []
    for mc_ver, info in raw.get("versions", {}).items():
        entries.append(
            VersionCatalogEntry(
                minecraft_version=str(mc_ver),
                label=str(info.get("label", mc_ver)),
                java_version=int(info["java_version"]),
                gradle_version=str(info["gradle_version"]),
                loom_version=str(info["loom_version"]),
                loom_plugin_id=str(info["loom_plugin_id"]),
                loader_version=str(info["loader_version"]),
                fabric_api_version=str(info["fabric_api_version"]),
                unobfuscated=bool(info.get("unobfuscated", False)),
                yarn_mappings=info.get("yarn_mappings"),
                pack_formats={k: int(v) for k, v in info.get("pack_formats", {}).items()},
            )
        )
    entries.sort(key=lambda e: McVersion.parse(e.minecraft_version))
    return entries


def _query_fabric_meta_online(mc_version: str, timeout: float = 3.5) -> Tuple[Optional[str], Optional[str]]:
    """Consulta opcionalmente Fabric Meta API para obtener yarn_mappings y loader_version reales."""
    yarn_ver: Optional[str] = None
    loader_ver: Optional[str] = None
    try:
        with urllib.request.urlopen(
            f"https://meta.fabricmc.net/v2/versions/yarn/{mc_version}", timeout=timeout
        ) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, list) and data:
                yarn_ver = data[0].get("version")
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        pass

    try:
        with urllib.request.urlopen(
            f"https://meta.fabricmc.net/v2/versions/loader/{mc_version}", timeout=timeout
        ) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, list) and data:
                loader_ver = data[0].get("loader", {}).get("version")
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        pass

    return yarn_ver, loader_ver


def _resolve_rule_dirs(raw_dirs: List[str]) -> List[Path]:
    out: List[Path] = []
    for rel in raw_dirs:
        p = Path(rel)
        if not p.is_absolute():
            p = (REPO_ROOT / p).resolve()
        out.append(p)
    return out


def _profile_from_entry(entry: VersionCatalogEntry, rule_dirs: List[Path], synthesized: bool = False) -> TargetProfile:
    mc = entry.minecraft_version
    java_ver = entry.java_version
    unobf = entry.unobfuscated
    return TargetProfile(
        profile_id=f"fabric-{mc}",
        loader="fabric",
        minecraft_version=mc,
        display_name=f"Fabric — Minecraft Java Edition {mc}",
        java_version=java_ver,
        gradle_version=entry.gradle_version,
        gradle_distribution_url=f"https://services.gradle.org/distributions/gradle-{entry.gradle_version}-bin.zip",
        loom_version=entry.loom_version,
        loom_plugin_id=entry.loom_plugin_id,
        loader_version=entry.loader_version,
        fabric_api_version=entry.fabric_api_version,
        unobfuscated=unobf,
        drop_yarn_mappings=unobf,
        migrate_mod_configurations=unobf,
        fabric_mod_json=FabricModJsonConfig(
            minecraft=f"~{mc}",
            fabricloader=f">={entry.loader_version}",
            fabric_api=f">={entry.fabric_api_version}",
            java=f">={java_ver}",
        ),
        mixin_compatibility_level=f"JAVA_{java_ver}",
        yarn_mappings=entry.yarn_mappings,
        pack_formats=dict(entry.pack_formats),
        rule_directories=rule_dirs,
        source_path=VERSIONS_CATALOG_PATH,
        synthesized=synthesized,
    )


def _load_neoforge_catalog() -> dict:
    with NEOFORGE_CATALOG_PATH.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_neoforge_profile_for_version(target_version: str) -> TargetProfile:
    """Construye un TargetProfile de NeoForge para cualquier versión de Minecraft >= 1.20.2."""
    ver = ensure_supported_target(target_version)
    raw = _load_neoforge_catalog()
    rule_dirs = _resolve_rule_dirs(raw.get("rule_directories", ["rules/fabric/milestones", "rules/fabric/26.3"]))
    raw_versions = raw.get("versions", {})

    sorted_keys = sorted(raw_versions.keys(), key=lambda s: McVersion.parse(s))
    matched_key = None
    for k in sorted_keys:
        if McVersion.parse(k) == ver:
            matched_key = k
            break

    synthesized = matched_key is None
    if matched_key is not None:
        info = raw_versions[matched_key]
        nf_ver = str(info["neoforge_version"])
    else:
        base_key = sorted_keys[0]
        for k in sorted_keys:
            if McVersion.parse(k) <= ver:
                base_key = k
        info = raw_versions[base_key]
        if ver >= V_26_1:
            nf_ver = f"{ver}.0.1"
        else:
            nf_ver = f"{ver.minor}.{ver.patch}.1"

    unobf = ver >= V_26_1
    java_ver = 25 if ver >= V_26_1 else (21 if ver >= V_1_20_5 else 17)
    gradle_ver = str(info["gradle_version"])
    moddev_ver = str(info.get("moddev_version", "2.0.80"))
    loader_range = str(info.get("loader_range", "[4,)"))

    return TargetProfile(
        profile_id=f"neoforge-{ver}",
        loader="neoforge",
        minecraft_version=str(ver),
        display_name=f"NeoForge — Minecraft Java Edition {ver}",
        java_version=java_ver,
        gradle_version=gradle_ver,
        gradle_distribution_url=f"https://services.gradle.org/distributions/gradle-{gradle_ver}-bin.zip",
        loom_version=moddev_ver,
        loom_plugin_id="net.neoforged.moddev",
        loader_version=nf_ver,
        fabric_api_version="",
        unobfuscated=unobf,
        drop_yarn_mappings=True,
        migrate_mod_configurations=False,
        fabric_mod_json=FabricModJsonConfig(
            minecraft=f"~{ver}",
            fabricloader=">=0.16.10",
            fabric_api="*",
            java=f">={java_ver}",
        ),
        mixin_compatibility_level=f"JAVA_{java_ver}",
        yarn_mappings=None,
        neoforge_version=nf_ver,
        neoforge_moddev_version=moddev_ver,
        neoforge_loader_range=loader_range,
        pack_formats={k: int(v) for k, v in info.get("pack_formats", {}).items()},
        rule_directories=rule_dirs,
        source_path=NEOFORGE_CATALOG_PATH,
        synthesized=synthesized,
    )


def load_profile_for_version(
    target_version: str,
    online_lookup: bool = False,
    target_loader: str = "fabric",
) -> TargetProfile:
    """Construye un TargetProfile para cualquier versión de Minecraft >= 1.20.2 (Fabric o NeoForge)."""
    if target_loader == "neoforge":
        return load_neoforge_profile_for_version(target_version)
    if target_loader != "fabric":
        raise ValueError(f"Loader objetivo no soportado: {target_loader!r}. Usa 'fabric' o 'neoforge'.")

    ver = ensure_supported_target(target_version)
    raw = _load_raw_catalog()
    rule_dirs = _resolve_rule_dirs(raw.get("rule_directories", ["rules/fabric/milestones", "rules/fabric/26.3"]))
    entries = list_catalog_versions()

    # 1. Coincidencia exacta en catálogo
    for entry in entries:
        if McVersion.parse(entry.minecraft_version) == ver:
            return _profile_from_entry(entry, rule_dirs, synthesized=False)

    # 2. Versión personalizada >= 1.20.2: heredar toolchain de la versión conocida más cercana inferior (o la última)
    base_entry = entries[0]
    for entry in entries:
        if McVersion.parse(entry.minecraft_version) <= ver:
            base_entry = entry

    unobf = ver >= V_26_1
    if ver >= V_26_1:
        java_ver = 25
    elif ver >= V_1_20_5:
        java_ver = 21
    else:
        java_ver = 17

    yarn_val: Optional[str] = None if unobf else f"{ver}+build.1"
    loader_val = base_entry.loader_version
    if online_lookup:
        meta_yarn, meta_loader = _query_fabric_meta_online(str(ver))
        if not unobf and meta_yarn:
            yarn_val = meta_yarn
        if meta_loader:
            loader_val = meta_loader

    fapi_prefix = base_entry.fabric_api_version.split("+", 1)[0]
    synthesized_entry = VersionCatalogEntry(
        minecraft_version=str(ver),
        label=f"{ver} (sintetizado desde {base_entry.minecraft_version})",
        java_version=java_ver,
        gradle_version=base_entry.gradle_version,
        loom_version=base_entry.loom_version,
        loom_plugin_id="net.fabricmc.fabric-loom" if unobf else base_entry.loom_plugin_id,
        loader_version=loader_val,
        fabric_api_version=f"{fapi_prefix}+{ver}",
        unobfuscated=unobf,
        yarn_mappings=yarn_val,
        pack_formats=dict(base_entry.pack_formats),
    )
    return _profile_from_entry(synthesized_entry, rule_dirs, synthesized=True)


def load_profile(
    profile_path: Optional[Path] = None,
    target_version: Optional[str] = None,
    online_lookup: bool = False,
    target_loader: str = "fabric",
) -> TargetProfile:
    """Carga un perfil YAML explícito o resuelve cualquier versión objetivo >= 1.20.2 (Fabric o NeoForge)."""
    if target_version is not None and profile_path is None:
        return load_profile_for_version(target_version, online_lookup=online_lookup, target_loader=target_loader)

    if profile_path is None:
        raw = _load_raw_catalog()
        return load_profile_for_version(
            str(raw.get("default_version", "26.3")),
            online_lookup=online_lookup,
            target_loader=target_loader,
        )

    path = Path(profile_path)
    if not path.is_absolute():
        candidate = REPO_ROOT / path
        if candidate.exists():
            path = candidate
    if not path.exists():
        raise FileNotFoundError(f"No se encontró el perfil objetivo: {path}")

    with path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)

    fmj = raw["fabric_mod_json"]
    rule_sets = raw.get("rule_sets", {})

    def _resolve_list(rel_paths: List[str]) -> List[Path]:
        resolved: List[Path] = []
        for rel in rel_paths:
            p = Path(rel)
            if not p.is_absolute():
                p = (REPO_ROOT / p).resolve()
            resolved.append(p)
        return resolved

    return TargetProfile(
        profile_id=str(raw["profile_id"]),
        loader=str(raw["loader"]),
        minecraft_version=str(raw["minecraft_version"]),
        display_name=str(raw.get("display_name", raw["profile_id"])),
        java_version=int(raw["java_version"]),
        gradle_version=str(raw["gradle_version"]),
        gradle_distribution_url=str(raw["gradle_distribution_url"]),
        loom_version=str(raw["loom_version"]),
        loom_plugin_id=str(raw.get("loom_plugin_id", "net.fabricmc.fabric-loom")),
        loader_version=str(raw["loader_version"]),
        fabric_api_version=str(raw["fabric_api_version"]),
        unobfuscated=bool(raw.get("unobfuscated", True)),
        drop_yarn_mappings=bool(raw.get("drop_yarn_mappings", True)),
        migrate_mod_configurations=bool(raw.get("migrate_mod_configurations", True)),
        fabric_mod_json=FabricModJsonConfig(
            minecraft=str(fmj["minecraft"]),
            fabricloader=str(fmj["fabricloader"]),
            fabric_api=str(fmj["fabric_api"]),
            java=str(fmj["java"]),
        ),
        mixin_compatibility_level=str(raw.get("mixin_compatibility_level", f"JAVA_{raw['java_version']}")),
        yarn_mappings=raw.get("yarn_mappings"),
        pack_formats={k: int(v) for k, v in raw.get("pack_formats", {}).items()},
        rule_sets_common=_resolve_list(rule_sets.get("common", [])),
        rule_sets_yarn_only=_resolve_list(rule_sets.get("yarn_only", [])),
        source_path=path.resolve(),
    )
