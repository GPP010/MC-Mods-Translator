from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from mc_migrator.phase2_ast.java_model import JavaFileAST, parse_java_file
from mc_migrator.phase2_ast.rule_schema import AstRule
from mc_migrator.reporting.models import RuleHit


MIXIN_ANNOTATION_SIMPLE_NAMES = {
    "Inject",
    "Redirect",
    "ModifyArg",
    "ModifyArgs",
    "ModifyVariable",
    "ModifyConstant",
    "ModifyReturnValue",
    "WrapOperation",
    "WrapWithCondition",
    "At",
    "Accessor",
    "Invoker",
}

JVM_CLASS_DESC_RE = re.compile(r"L([a-zA-Z0-9_/$]+);")
TARGET_MEMBER_RE = re.compile(r"L([a-zA-Z0-9_/$]+);([a-zA-Z0-9_$<>]+)(\([^)]*\).*)?")


def _fqn_to_internal(fqn: str) -> str:
    return fqn.replace(".", "/")


def _internal_to_fqn(internal: str) -> str:
    return internal.replace("/", ".").replace("$", ".")


def translate_mixin_descriptors(
    source: str,
    rules: List[AstRule],
) -> Tuple[str, List[RuleHit]]:
    """Traduce descriptores JVM (`Lnet/minecraft/...;`) y nombres de métodos dentro de anotaciones Mixin.

    Se ejecuta únicamente en archivos que contienen `@Mixin`, para migraciones hacia MC desofuscado (26.1+).
    """
    ast: JavaFileAST = parse_java_file(source)
    has_mixin = any(
        ann.name == "Mixin" or ann.resolved_fqn == "org.spongepowered.asm.mixin.Mixin"
        for ann in ast.annotations
    )
    if not has_mixin:
        return source, []

    # Construir mapas internos de clases (internal -> internal) y métodos por dueño
    class_map: Dict[str, str] = {}
    method_map_by_owner: Dict[str, Dict[str, str]] = {}

    for r in rules:
        if r.type == "rename_type":
            old_int = _fqn_to_internal(r.match["old_fqn"])
            new_int = _fqn_to_internal(r.action["new_fqn"])
            if old_int != new_int:
                class_map[old_int] = new_int
        elif r.type in ("rename_method", "rename_override"):
            owner = r.match.get("owner")
            old_m = r.match.get("method")
            new_m = r.action.get("new_method")
            if owner and old_m and new_m and old_m != new_m:
                method_map_by_owner.setdefault(owner, {})[old_m] = new_m

    if not class_map and not method_map_by_owner:
        return source, []

    # Detectar el/los tipos objetivo declarados en `@Mixin(TargetClass.class)`
    mixin_target_owners: List[str] = []
    for ann in ast.annotations:
        if ann.name == "Mixin" or ann.resolved_fqn == "org.spongepowered.asm.mixin.Mixin":
            for m in re.finditer(r"([A-Za-z_][A-Za-z0-9_.]*)\.class", ann.raw_args):
                mixin_target_owners.append(ast.resolve_type(m.group(1)))

    # Recopilar spans de anotaciones Mixin donde pueden vivir strings `target = "..."` / `method = "..."`
    ann_ranges: List[Tuple[int, int]] = []
    for ann in ast.annotations:
        simple = ann.name.rsplit(".", 1)[-1]
        if simple in MIXIN_ANNOTATION_SIMPLE_NAMES and ann.raw_args:
            ann_ranges.append((ann.start, ann.end))

    if not ann_ranges:
        return source, []

    def _in_mixin_ann(pos: int) -> bool:
        return any(s <= pos <= e for s, e in ann_ranges)

    def _translate_descriptor_string(inner: str) -> str:
        # 1. Traducir `Lowner;methodName(desc)` cuando el método pertenece al owner
        def _repl_member(m: re.Match) -> str:
            raw_owner = m.group(1)
            raw_member = m.group(2)
            raw_desc = m.group(3) or ""
            new_owner = class_map.get(raw_owner, raw_owner)
            owner_fqn = _internal_to_fqn(new_owner)
            new_member = method_map_by_owner.get(owner_fqn, {}).get(raw_member, raw_member)
            new_desc = JVM_CLASS_DESC_RE.sub(
                lambda dm: f"L{class_map.get(dm.group(1), dm.group(1))};",
                raw_desc,
            )
            return f"L{new_owner};{new_member}{new_desc}"

        if ";" in inner:
            translated = TARGET_MEMBER_RE.sub(_repl_member, inner)
            # También traducir descriptores sueltos `Lold/Class;` que no fueran seguidos por método
            translated = JVM_CLASS_DESC_RE.sub(
                lambda dm: f"L{class_map.get(dm.group(1), dm.group(1))};",
                translated,
            )
            return translated

        # 2. Nombre simple de método en `method = "useOnBlock"` respecto a los `@Mixin(Target.class)`
        if re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", inner):
            for owner_fqn in mixin_target_owners:
                mapped = method_map_by_owner.get(owner_fqn, {}).get(inner)
                if mapped:
                    return mapped

        return inner

    # Recorrer tokens STRING dentro de anotaciones Mixin
    edits: List[Tuple[int, int, str, RuleHit]] = []
    for tok in ast.tokens:
        if tok.kind != "STRING" or not _in_mixin_ann(tok.start):
            continue
        if len(tok.value) < 2 or not (tok.value.startswith('"') and tok.value.endswith('"')):
            continue
        inner = tok.value[1:-1]
        new_inner = _translate_descriptor_string(inner)
        if new_inner != inner:
            edits.append(
                (
                    tok.start,
                    tok.end,
                    f'"{new_inner}"',
                    RuleHit(
                        rule_id="mixin-descriptor-translate",
                        rule_type="mixin_descriptor",
                        line=tok.line,
                        summary=f"Mixin descriptor `\"{inner}\"` → `\"{new_inner}\"`",
                    ),
                )
            )

    if not edits:
        return source, []

    out = source
    for s, e, repl, _ in reversed(edits):
        out = out[:s] + repl + out[e:]

    return out, [e[3] for e in edits]
