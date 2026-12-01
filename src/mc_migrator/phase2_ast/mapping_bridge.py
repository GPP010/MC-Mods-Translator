from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from mc_migrator.phase2_ast.tiny_mappings import (
    MappingBundle,
    load_tiny_mappings_file,
    parse_tiny_v1_text,
    parse_tiny_v2_text,
    write_bundle_as_tiny_v2,
)
from mc_migrator.platform_utils import get_app_cache_dir, get_loom_cache_dirs


PROGUARD_CLASS_RE = re.compile(r"^([^\s]+)\s+->\s+([^\s:]+):\s*$")
PROGUARD_METHOD_RE = re.compile(r"^\s+(?:\d+:\d+:)?[^\s]+\s+([^\s(]+)\(([^)]*)\)\s+->\s+([^\s]+)\s*$")
PROGUARD_FIELD_RE = re.compile(r"^\s+[^\s]+\s+([^\s(]+)\s+->\s+([^\s]+)\s*$")


@dataclass
class ProguardTable:
    """Representa mappings oficiales de Mojang en formato ProGuard (`mojang <-> official`)."""

    obf_to_mojang_class: Dict[str, str] = field(default_factory=dict)
    obf_to_mojang_method: Dict[Tuple[str, str, int], str] = field(default_factory=dict)  # (obf_cls, obf_m, arity) -> mojang_m
    obf_to_mojang_field: Dict[Tuple[str, str], str] = field(default_factory=dict)  # (obf_cls, obf_f) -> mojang_f


def _normalize_class_fqn(name: str) -> str:
    return name.replace("/", ".").replace("$", ".")


def parse_proguard_text(text: str) -> ProguardTable:
    """Parsea un archivo ProGuard `client.txt` de Mojang (formato oficial de mappings)."""
    table = ProguardTable()
    current_obf_cls: Optional[str] = None

    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        if not line.startswith(" "):
            cm = PROGUARD_CLASS_RE.match(line)
            if cm:
                mojang_cls = _normalize_class_fqn(cm.group(1))
                obf_cls = _normalize_class_fqn(cm.group(2))
                current_obf_cls = obf_cls
                table.obf_to_mojang_class[obf_cls] = mojang_cls
            else:
                current_obf_cls = None
            continue

        if not current_obf_cls:
            continue

        mm = PROGUARD_METHOD_RE.match(line)
        if mm:
            mojang_m, raw_args, obf_m = mm.group(1), mm.group(2).strip(), mm.group(3)
            if not mojang_m.startswith("<"):
                arity = 0 if not raw_args else len([a for a in raw_args.split(",") if a.strip()])
                table.obf_to_mojang_method[(current_obf_cls, obf_m, arity)] = mojang_m
            continue

        fm = PROGUARD_FIELD_RE.match(line)
        if fm:
            mojang_f, obf_f = fm.group(1), fm.group(2)
            table.obf_to_mojang_field[(current_obf_cls, obf_f)] = mojang_f

    return table


def compose_yarn_to_mojang(
    yarn_bundle: MappingBundle,
    intermediary_bundle: MappingBundle,
    proguard: ProguardTable,
) -> MappingBundle:
    """Cruza Yarn (`intermediary -> named`) + Intermediary (`official -> intermediary`) + Mojmap (`official -> mojang`).

    Genera un `MappingBundle` directo `yarn -> mojang` 100% determinista sin LLM.
    """
    out = MappingBundle(source_namespace="yarn", target_namespace="mojang")

    # 1. Invertir intermediary_bundle: inter_cls -> obf_cls
    inter_to_obf_cls: Dict[str, str] = {
        inter_cls: obf_cls for obf_cls, inter_cls in intermediary_bundle.classes.items()
    }
    # 2. Clases: yarn_cls -> inter_cls -> obf_cls -> mojang_cls
    inter_to_mojang_cls: Dict[str, str] = {}
    for obf_cls, inter_cls in intermediary_bundle.classes.items():
        moj_cls = proguard.obf_to_mojang_class.get(obf_cls)
        if moj_cls:
            inter_to_mojang_cls[inter_cls] = moj_cls

    for inter_cls, yarn_cls in yarn_bundle.classes.items():
        moj_cls = inter_to_mojang_cls.get(inter_cls)
        if moj_cls and yarn_cls != moj_cls:
            out.classes[yarn_cls] = moj_cls

    # 3. Métodos:
    # intermediary_bundle.methods tiene (inter_cls, obf_m, arity) -> inter_m
    # yarn_bundle.methods tiene (yarn_cls, inter_m, arity) -> yarn_m
    yarn_to_inter_cls = {yarn_cls: inter_cls for inter_cls, yarn_cls in yarn_bundle.classes.items()}
    inter_method_to_obf: Dict[Tuple[str, str, int], Tuple[str, str]] = {}
    for (inter_cls, obf_m, arity), inter_m in intermediary_bundle.methods.items():
        obf_cls = inter_to_obf_cls.get(inter_cls)
        if obf_cls:
            inter_method_to_obf[(inter_cls, inter_m, arity)] = (obf_cls, obf_m)

    for (yarn_cls, inter_m, arity), yarn_m in yarn_bundle.methods.items():
        inter_cls = yarn_to_inter_cls.get(yarn_cls, yarn_cls)
        moj_cls = inter_to_mojang_cls.get(inter_cls)
        obf_pair = inter_method_to_obf.get((inter_cls, inter_m, arity))
        if moj_cls and obf_pair:
            obf_cls, obf_m = obf_pair
            moj_m = proguard.obf_to_mojang_method.get((obf_cls, obf_m, arity))
            if moj_m and yarn_m != moj_m:
                out.methods[(moj_cls, yarn_m, arity)] = moj_m

    # 4. Campos:
    inter_field_to_obf: Dict[Tuple[str, str], Tuple[str, str]] = {}
    for (inter_cls, obf_f), inter_f in intermediary_bundle.fields.items():
        obf_cls = inter_to_obf_cls.get(inter_cls)
        if obf_cls:
            inter_field_to_obf[(inter_cls, inter_f)] = (obf_cls, obf_f)

    for (yarn_cls, inter_f), yarn_f in yarn_bundle.fields.items():
        inter_cls = yarn_to_inter_cls.get(yarn_cls, yarn_cls)
        moj_cls = inter_to_mojang_cls.get(inter_cls)
        obf_pair = inter_field_to_obf.get((inter_cls, inter_f))
        if moj_cls and obf_pair:
            obf_cls, obf_f = obf_pair
            moj_f = proguard.obf_to_mojang_field.get((obf_cls, obf_f))
            if moj_f and yarn_f != moj_f:
                out.fields[(moj_cls, yarn_f)] = moj_f

    return out


def compose_yarn_to_yarn(
    yarn_from: MappingBundle,
    yarn_to: MappingBundle,
) -> MappingBundle:
    """Cruza dos versiones de Yarn (ej. `1.20.4 -> 1.21.4`) usando `intermediary` como puente exacto."""
    out = MappingBundle(source_namespace="yarn_from", target_namespace="yarn_to")

    for inter_cls, old_cls in yarn_from.classes.items():
        new_cls = yarn_to.classes.get(inter_cls)
        if new_cls and old_cls != new_cls:
            out.classes[old_cls] = new_cls

    from_yarn_to_inter = {y: inter for inter, y in yarn_from.classes.items()}
    to_yarn_to_inter = {y: inter for inter, y in yarn_to.classes.items()}

    # Indexar métodos/campos destino por (inter_cls, inter_member)
    to_methods_by_inter: Dict[Tuple[str, str, int], Tuple[str, str]] = {}
    for (to_cls, inter_m, arity), new_m in yarn_to.methods.items():
        inter_cls = to_yarn_to_inter.get(to_cls, to_cls)
        to_methods_by_inter[(inter_cls, inter_m, arity)] = (to_cls, new_m)

    for (from_cls, inter_m, arity), old_m in yarn_from.methods.items():
        inter_cls = from_yarn_to_inter.get(from_cls, from_cls)
        target_pair = to_methods_by_inter.get((inter_cls, inter_m, arity))
        if target_pair:
            new_cls, new_m = target_pair
            if old_m != new_m:
                out.methods[(new_cls, old_m, arity)] = new_m

    to_fields_by_inter: Dict[Tuple[str, str], Tuple[str, str]] = {}
    for (to_cls, inter_f), new_f in yarn_to.fields.items():
        inter_cls = to_yarn_to_inter.get(to_cls, to_cls)
        to_fields_by_inter[(inter_cls, inter_f)] = (to_cls, new_f)

    for (from_cls, inter_f), old_f in yarn_from.fields.items():
        inter_cls = from_yarn_to_inter.get(from_cls, from_cls)
        target_pair = to_fields_by_inter.get((inter_cls, inter_f))
        if target_pair:
            new_cls, new_f = target_pair
            if old_f != new_f:
                out.fields[(new_cls, old_f)] = new_f

    return out


def get_cached_bridge_path(from_mc: str, to_mc: str, mode: str = "yarn-to-mojang") -> Path:
    safe_from = re.sub(r"[^0-9A-Za-z._-]", "_", from_mc)
    safe_to = re.sub(r"[^0-9A-Za-z._-]", "_", to_mc)
    return get_app_cache_dir() / "mappings" / f"{mode}-{safe_from}-to-{safe_to}.tiny"


def discover_cached_mapping_file(from_mc: Optional[str], to_mc: str, unobfuscated_target: bool) -> Optional[Path]:
    """Busca automáticamente una tabla preconstruida en la caché local de la app o en Fabric Loom."""
    cache_dir = get_app_cache_dir() / "mappings"
    if cache_dir.is_dir():
        mode = "yarn-to-mojang" if unobfuscated_target else "yarn-to-yarn"
        if from_mc:
            exact = get_cached_bridge_path(from_mc, to_mc, mode=mode)
            if exact.exists():
                return exact
        # Si no hay exacto por from_mc, buscar cualquier bridge hacia to_mc o del mismo modo
        for cand in sorted(cache_dir.glob(f"{mode}-*-to-{to_mc}.tiny")):
            return cand
        if unobfuscated_target:
            for cand in sorted(cache_dir.glob("yarn-to-mojang-*.tiny")):
                return cand

    # Buscar archivos .tiny ya descargados en ~/.gradle/caches/fabric-loom/ (solo si tienen yarn + mojang/named)
    for loom_dir in get_loom_cache_dirs():
        for tiny_file in sorted(loom_dir.rglob("*.tiny"))[:40]:
            try:
                head = tiny_file.read_text(encoding="utf-8", errors="ignore").splitlines()[0]
                if "yarn" in head and ("mojang" in head or "official" in head):
                    return tiny_file
            except (OSError, IndexError):
                continue

    return None


def _http_get_bytes(url: str, timeout: float = 15.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "MC-Mods-Transformer/0.2"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _download_yarn_bundle(mc_version: str) -> MappingBundle:
    meta_raw = _http_get_bytes(f"https://meta.fabricmc.net/v2/versions/yarn/{urllib.parse.quote(mc_version)}")
    meta = json.loads(meta_raw.decode("utf-8"))
    if not isinstance(meta, list) or not meta:
        raise RuntimeError(f"No se encontró Yarn en Fabric Meta para Minecraft {mc_version}.")
    yarn_ver = meta[0]["version"]
    enc = urllib.parse.quote(yarn_ver)
    jar_url = f"https://maven.fabricmc.net/net/fabricmc/yarn/{enc}/yarn-{enc}-v2.jar"
    jar_bytes = _http_get_bytes(jar_url, timeout=30.0)
    import io
    with zipfile.ZipFile(io.BytesIO(jar_bytes), "r") as zf:
        tiny_text = zf.read("mappings/mappings.tiny").decode("utf-8", errors="replace")
    return parse_tiny_v2_text(tiny_text, src_ns="intermediary", dst_ns="named")


def _download_intermediary_bundle(mc_version: str) -> MappingBundle:
    enc = urllib.parse.quote(mc_version)
    jar_url = f"https://maven.fabricmc.net/net/fabricmc/intermediary/{enc}/intermediary-{enc}-v2.jar"
    jar_bytes = _http_get_bytes(jar_url, timeout=30.0)
    import io
    with zipfile.ZipFile(io.BytesIO(jar_bytes), "r") as zf:
        tiny_text = zf.read("mappings/mappings.tiny").decode("utf-8", errors="replace")
    return parse_tiny_v2_text(tiny_text, src_ns="official", dst_ns="intermediary")


def _download_mojang_proguard(mc_version: str) -> ProguardTable:
    manifest = json.loads(
        _http_get_bytes("https://piston-meta.mojang.com/mc/game/version_manifest_v2.json").decode("utf-8")
    )
    ver_url = None
    for v in manifest.get("versions", []):
        if v.get("id") == mc_version:
            ver_url = v.get("url")
            break
    if not ver_url:
        raise RuntimeError(f"No se encontró Minecraft {mc_version} en piston-meta.mojang.com.")
    ver_json = json.loads(_http_get_bytes(ver_url).decode("utf-8"))
    client_map_url = ver_json.get("downloads", {}).get("client_mappings", {}).get("url")
    if not client_map_url:
        raise RuntimeError(f"Minecraft {mc_version} no publica `client_mappings` ProGuard (puede ser ya desofuscado).")
    txt = _http_get_bytes(client_map_url, timeout=45.0).decode("utf-8", errors="replace")
    return parse_proguard_text(txt)


def fetch_and_cache_mapping_bridge(
    from_mc: str,
    to_mc: str,
    mode: str = "yarn-to-mojang",
) -> Tuple[Path, MappingBundle]:
    """Descarga y cruza mappings reales oficiales (Fabric Maven + Mojang) guardándolos en caché local.

    Modos:
      - `yarn-to-mojang`: cruza Yarn(`from_mc`) + Intermediary(`from_mc`) + Mojang ProGuard(`from_mc`).
      - `yarn-to-yarn`: cruza Yarn(`from_mc`) + Yarn(`to_mc`) por `intermediary`.
    """
    out_path = get_cached_bridge_path(from_mc, to_mc, mode=mode)
    if mode == "yarn-to-yarn":
        y_from = _download_yarn_bundle(from_mc)
        y_to = _download_yarn_bundle(to_mc)
        bundle = compose_yarn_to_yarn(y_from, y_to)
    elif mode == "yarn-to-mojang":
        y_from = _download_yarn_bundle(from_mc)
        inter = _download_intermediary_bundle(from_mc)
        pg = _download_mojang_proguard(from_mc)
        bundle = compose_yarn_to_mojang(y_from, inter, pg)
    else:
        raise ValueError(f"Modo de puente de mappings no válido: {mode!r}")

    write_bundle_as_tiny_v2(bundle, out_path)
    bundle.source_path = out_path
    return out_path, bundle
