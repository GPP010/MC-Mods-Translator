from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from mc_migrator.phase2_ast.rule_schema import AstRule
from mc_migrator.platform_utils import write_utf8_text


@dataclass
class MappingBundle:
    """Almacena tablas de traducción clase/método/campo extraídas de Tiny v1/v2 o ProGuard."""

    source_namespace: str
    target_namespace: str
    classes: Dict[str, str] = field(default_factory=dict)  # old_fqn -> new_fqn
    methods: Dict[Tuple[str, str, int], str] = field(default_factory=dict)  # (new_owner_fqn, old_name, arity) -> new_name
    fields: Dict[Tuple[str, str], str] = field(default_factory=dict)  # (new_owner_fqn, old_name) -> new_name
    source_path: Optional[Path] = None


def _internal_to_fqn(internal: str) -> str:
    """Convierte `net/minecraft/item/Item$Settings` en `net.minecraft.item.Item.Settings`."""
    return internal.replace("/", ".").replace("$", ".")


def _fqn_to_internal(fqn: str) -> str:
    return fqn.replace(".", "/")


def _count_jvm_method_arity(desc: str) -> int:
    """Cuenta el número de parámetros en un descriptor JVM como `(Lnet/minecraft/world/World;IF[B)V`."""
    if not desc.startswith("("):
        return -1
    end = desc.find(")")
    if end == -1:
        return -1
    params = desc[1:end]
    i = 0
    arity = 0
    while i < len(params):
        ch = params[i]
        if ch == "[":
            i += 1
            continue
        if ch == "L":
            semi = params.find(";", i)
            if semi == -1:
                return -1
            arity += 1
            i = semi + 1
        else:
            arity += 1
            i += 1
    return arity


def parse_tiny_v1_text(
    text: str,
    src_ns: str = "official",
    dst_ns: str = "intermediary",
    source_path: Optional[Path] = None,
) -> MappingBundle:
    """Parsea un archivo Tiny v1 (formato usado por Fabric Intermediary `v1\\tofficial\\tintermediary`)."""
    lines = text.splitlines()
    if not lines:
        raise ValueError("El archivo de mappings Tiny v1 está vacío.")

    header = lines[0].split("\t")
    if len(header) < 3 or header[0] != "v1":
        raise ValueError("Formato Tiny v1 no reconocido.")

    namespaces = header[1:]
    if src_ns not in namespaces or dst_ns not in namespaces:
        src_idx = 0
        dst_idx = 1 if len(namespaces) > 1 else 0
    else:
        src_idx = namespaces.index(src_ns)
        dst_idx = namespaces.index(dst_ns)

    bundle = MappingBundle(
        source_namespace=namespaces[src_idx],
        target_namespace=namespaces[dst_idx],
        source_path=source_path,
    )

    # Primero recolectar clases para poder resolver el dueño destino en métodos/campos
    cls_map_internal: Dict[str, str] = {}
    for raw_line in lines[1:]:
        if raw_line.startswith("CLASS\t"):
            parts = raw_line.split("\t")[1:]
            if len(parts) > max(src_idx, dst_idx):
                old_int = parts[src_idx].strip()
                new_int = parts[dst_idx].strip()
                if old_int and new_int:
                    cls_map_internal[old_int] = new_int
                    old_fqn = _internal_to_fqn(old_int)
                    new_fqn = _internal_to_fqn(new_int)
                    if old_fqn != new_fqn:
                        bundle.classes[old_fqn] = new_fqn

    for raw_line in lines[1:]:
        if raw_line.startswith("METHOD\t"):
            # METHOD\t<owner_ns0>\t<desc>\t<name_ns0>\t<name_ns1>...
            parts = raw_line.split("\t")
            if len(parts) > 3 + max(src_idx, dst_idx):
                owner_ns0 = parts[1].strip()
                desc = parts[2].strip()
                names = parts[3:]
                old_m = names[src_idx].strip()
                new_m = names[dst_idx].strip()
                owner_dst = cls_map_internal.get(owner_ns0, owner_ns0)
                arity = _count_jvm_method_arity(desc)
                if old_m and new_m and old_m != new_m and not old_m.startswith("<") and arity >= 0:
                    bundle.methods[(_internal_to_fqn(owner_dst), old_m, arity)] = new_m
        elif raw_line.startswith("FIELD\t"):
            # FIELD\t<owner_ns0>\t<desc>\t<name_ns0>\t<name_ns1>...
            parts = raw_line.split("\t")
            if len(parts) > 3 + max(src_idx, dst_idx):
                owner_ns0 = parts[1].strip()
                names = parts[3:]
                old_f = names[src_idx].strip()
                new_f = names[dst_idx].strip()
                owner_dst = cls_map_internal.get(owner_ns0, owner_ns0)
                if old_f and new_f and old_f != new_f:
                    bundle.fields[(_internal_to_fqn(owner_dst), old_f)] = new_f

    return bundle


def parse_tiny_v2_text(
    text: str,
    src_ns: str = "named",
    dst_ns: str = "official",
    source_path: Optional[Path] = None,
) -> MappingBundle:
    """Parsea un archivo Tiny v2 (o delega a Tiny v1 si la cabecera empieza por `v1\\t`)."""
    lines = text.splitlines()
    if not lines:
        raise ValueError("El archivo de mappings Tiny está vacío.")

    if lines[0].startswith("v1\t"):
        return parse_tiny_v1_text(text, src_ns=src_ns, dst_ns=dst_ns, source_path=source_path)

    header = lines[0].split("\t")
    if len(header) < 5 or header[0] != "tiny" or header[1] != "2":
        raise ValueError("Formato no reconocido: se esperaba cabecera Tiny v2 (`tiny\\t2\\t0\\t...`) o Tiny v1 (`v1\\t...`).")

    namespaces = header[3:]

    def _pick_ns(preferred: str, fallbacks: Tuple[str, ...]) -> Optional[int]:
        for cand in (preferred, *fallbacks):
            if cand in namespaces:
                return namespaces.index(cand)
        return None

    src_idx = _pick_ns(src_ns, ("yarn", "named", "intermediary"))
    dst_idx = _pick_ns(dst_ns, ("mojang", "mojmap", "official", "named"))
    if src_idx is None or dst_idx is None or src_idx == dst_idx:
        raise ValueError(
            f"No se pudieron resolver namespaces `{src_ns}` -> `{dst_ns}` en {namespaces}."
        )

    bundle = MappingBundle(
        source_namespace=namespaces[src_idx],
        target_namespace=namespaces[dst_idx],
        source_path=source_path,
    )

    current_dst_owner: Optional[str] = None

    for raw_line in lines[1:]:
        if not raw_line:
            continue
        if raw_line.startswith("c\t"):
            parts = raw_line.split("\t")[1:]
            if len(parts) > max(src_idx, dst_idx):
                old_internal = parts[src_idx].strip()
                new_internal = parts[dst_idx].strip()
                if old_internal and new_internal:
                    old_fqn = _internal_to_fqn(old_internal)
                    new_fqn = _internal_to_fqn(new_internal)
                    current_dst_owner = new_fqn
                    if old_fqn != new_fqn:
                        bundle.classes[old_fqn] = new_fqn
                else:
                    current_dst_owner = None
            continue

        if current_dst_owner and raw_line.startswith("\t"):
            if raw_line.startswith("\tm\t"):
                parts = raw_line[3:].split("\t")
                if len(parts) > max(src_idx, dst_idx) + 1:
                    desc = parts[0]
                    names = parts[1:]
                    old_m = names[src_idx].strip()
                    new_m = names[dst_idx].strip()
                    arity = _count_jvm_method_arity(desc)
                    if old_m and new_m and old_m != new_m and not old_m.startswith("<") and arity >= 0:
                        bundle.methods[(current_dst_owner, old_m, arity)] = new_m
            elif raw_line.startswith("\tf\t"):
                parts = raw_line[3:].split("\t")
                if len(parts) > max(src_idx, dst_idx) + 1:
                    names = parts[1:]
                    old_f = names[src_idx].strip()
                    new_f = names[dst_idx].strip()
                    if old_f and new_f and old_f != new_f:
                        bundle.fields[(current_dst_owner, old_f)] = new_f

    return bundle


def write_bundle_as_tiny_v2(bundle: MappingBundle, output_path: Path) -> Path:
    """Serializa un MappingBundle a formato Tiny v2 estándar para reutilizarlo en caché offline."""
    lines: List[str] = [f"tiny\t2\t0\t{bundle.source_namespace}\t{bundle.target_namespace}"]

    # Agrupar métodos y campos por clase destino
    methods_by_dst: Dict[str, List[Tuple[str, int, str]]] = {}
    for (dst_owner, old_m, arity), new_m in sorted(bundle.methods.items()):
        methods_by_dst.setdefault(dst_owner, []).append((old_m, arity, new_m))

    fields_by_dst: Dict[str, List[Tuple[str, str]]] = {}
    for (dst_owner, old_f), new_f in sorted(bundle.fields.items()):
        fields_by_dst.setdefault(dst_owner, []).append((old_f, new_f))

    # Invertir clases para tener old_fqn de cada dst_owner
    dst_to_old: Dict[str, str] = {new_fqn: old_fqn for old_fqn, new_fqn in bundle.classes.items()}
    all_dst_owners = sorted(set(dst_to_old.keys()) | set(methods_by_dst.keys()) | set(fields_by_dst.keys()))

    for dst_fqn in all_dst_owners:
        old_fqn = dst_to_old.get(dst_fqn, dst_fqn)
        lines.append(f"c\t{_fqn_to_internal(old_fqn)}\t{_fqn_to_internal(dst_fqn)}")
        for old_m, arity, new_m in methods_by_dst.get(dst_fqn, []):
            synth_desc = "(" + ("I" * arity) + ")V"
            lines.append(f"\tm\t{synth_desc}\t{old_m}\t{new_m}")
        for old_f, new_f in fields_by_dst.get(dst_fqn, []):
            lines.append(f"\tf\tI\t{old_f}\t{new_f}")

    write_utf8_text(output_path, "\n".join(lines) + "\n")
    return output_path


def load_tiny_mappings_file(
    path: Path,
    src_ns: str = "yarn",
    dst_ns: str = "mojang",
) -> MappingBundle:
    """Carga mappings Tiny v1/v2 desde un archivo `.tiny` o un `.jar`/`.zip` que contenga `mappings.tiny`."""
    resolved = path.resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"Archivo de mappings no encontrado: {resolved}")

    if resolved.suffix.lower() in {".jar", ".zip"}:
        with zipfile.ZipFile(resolved, "r") as zf:
            tiny_entry = None
            for name in zf.namelist():
                if name.endswith("mappings.tiny") or name.endswith(".tiny"):
                    tiny_entry = name
                    break
            if not tiny_entry:
                raise ValueError(f"El archivo {resolved.name} no contiene ningún fichero `.tiny`.")
            text = zf.read(tiny_entry).decode("utf-8", errors="replace")
    else:
        text = resolved.read_text(encoding="utf-8", errors="replace")

    return parse_tiny_v2_text(text, src_ns=src_ns, dst_ns=dst_ns, source_path=resolved)


def bundle_to_ast_rules(bundle: MappingBundle, existing_type_keys: Optional[set[str]] = None) -> List[AstRule]:
    """Convierte un MappingBundle en reglas AST deterministas (sin pisar reglas manuales prioritarias)."""
    existing = existing_type_keys or set()
    rules: List[AstRule] = []
    idx = 0

    for old_fqn, new_fqn in bundle.classes.items():
        if old_fqn in existing:
            continue
        idx += 1
        rules.append(
            AstRule(
                id=f"tiny-type-{idx}",
                type="rename_type",
                match={"old_fqn": old_fqn},
                action={"new_fqn": new_fqn},
                description=f"Mappings ({bundle.source_namespace}->{bundle.target_namespace}): {old_fqn} -> {new_fqn}",
                source_file=bundle.source_path,
            )
        )

    for (owner_fqn, old_m, arity), new_m in bundle.methods.items():
        idx += 1
        rules.append(
            AstRule(
                id=f"tiny-method-{idx}",
                type="rename_method",
                match={"owner": owner_fqn, "method": old_m, "arity": arity},
                action={"new_method": new_m},
                source_file=bundle.source_path,
            )
        )
        rules.append(
            AstRule(
                id=f"tiny-override-{idx}",
                type="rename_override",
                match={"owner": owner_fqn, "method": old_m, "arity": arity},
                action={"new_method": new_m},
                source_file=bundle.source_path,
            )
        )

    for (owner_fqn, old_f), new_f in bundle.fields.items():
        idx += 1
        rules.append(
            AstRule(
                id=f"tiny-field-{idx}",
                type="rename_field",
                match={"owner": owner_fqn, "field": old_f},
                action={"new_field": new_f},
                source_file=bundle.source_path,
            )
        )

    return rules
