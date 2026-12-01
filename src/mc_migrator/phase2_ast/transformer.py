from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Dict, List, Optional, Set, Tuple

from mc_migrator.phase2_ast.java_model import JavaFileAST, parse_java_file
from mc_migrator.phase2_ast.mixin_translator import translate_mixin_descriptors
from mc_migrator.phase2_ast.rule_schema import AstRule
from mc_migrator.phase2_ast.structural_rewrites import (
    clean_unused_and_duplicate_imports,
    inject_registry_keys_1212,
)
from mc_migrator.reporting.models import ManualReviewItem, RuleHit

if TYPE_CHECKING:
    from mc_migrator.phase2_ast.project_index import ProjectIndex


@dataclass
class _SpanEdit:
    start: int
    end: int
    replacement: str
    hit: RuleHit


def _apply_non_overlapping_edits(source: str, edits: List[_SpanEdit]) -> Tuple[str, List[RuleHit]]:
    """Aplica el máximo conjunto de ediciones no solapadas preservando los offsets exactos."""
    if not edits:
        return source, []

    # Ordenar por inicio ascendente; a igual inicio, preferir el span más corto o el primero
    ordered = sorted(edits, key=lambda e: (e.start, e.end))
    selected: List[_SpanEdit] = []
    last_end = -1
    for ed in ordered:
        if ed.start >= last_end:
            selected.append(ed)
            last_end = ed.end

    # Aplicar de atrás hacia delante
    out = source
    for ed in reversed(selected):
        out = out[: ed.start] + ed.replacement + out[ed.end :]

    return out, [e.hit for e in selected]


def _render_template(template: str, receiver: str, args: List[str]) -> str:
    """Renderiza una plantilla con placeholders `$receiver`, `$arg0..$argN` y `$args`."""
    result = template
    result = result.replace("$receiver", receiver)
    result = result.replace("$args", ", ".join(args))
    # Sustituir $arg10 antes que $arg1
    for idx in range(len(args) - 1, -1, -1):
        result = result.replace(f"$arg{idx}", args[idx])
    return result


def _ensure_imports(source: str, add_imports: Set[str], remove_imports: Set[str]) -> str:
    """Añade/elimina declaraciones `import` de forma limpia sin romper comentarios ni formato."""
    if not add_imports and not remove_imports:
        return source

    ast = parse_java_file(source)
    existing_fqns = {imp.fqn for imp in ast.imports if not imp.is_static}

    # 1. Eliminar imports explícitamente solicitados
    if remove_imports:
        remove_spans: List[Tuple[int, int]] = []
        for imp in ast.imports:
            if not imp.is_static and imp.fqn in remove_imports:
                end = imp.end
                if end < len(source) and source[end] == "\r":
                    end += 1
                if end < len(source) and source[end] == "\n":
                    end += 1
                remove_spans.append((imp.start, end))
        for s, e in reversed(remove_spans):
            source = source[:s] + source[e:]
        if remove_spans:
            ast = parse_java_file(source)
            existing_fqns = {imp.fqn for imp in ast.imports if not imp.is_static}

    # 2. Añadir imports nuevos no presentes
    to_insert: List[str] = []
    for fqn in sorted(add_imports):
        if fqn in existing_fqns:
            continue
        pkg = fqn.rsplit(".", 1)[0] if "." in fqn else ""
        if pkg and pkg in ast.wildcard_packages:
            continue
        to_insert.append(f"import {fqn};")

    if not to_insert:
        return source

    block = "\n".join(to_insert)
    if ast.imports:
        pos = ast.import_section_end
        return source[:pos] + "\n" + block + source[pos:]
    if ast.package_end > 0:
        pos = ast.package_end
        return source[:pos] + "\n\n" + block + source[pos:]
    return block + "\n\n" + source


def _pass_packages_and_types(
    source: str,
    pkg_rules: List[AstRule],
    type_rules: List[AstRule],
) -> Tuple[str, List[RuleHit]]:
    """Pass 1 atómico: aplica rename_package y rename_type sin colisiones entre nombres intercambiados."""
    if not pkg_rules and not type_rules:
        return source, []

    ast = parse_java_file(source)
    edits: List[_SpanEdit] = []

    type_by_old_fqn: Dict[str, AstRule] = {r.match["old_fqn"]: r for r in type_rules}
    # Mapa de renombre de identificador simple basado en los imports originales de ESTE archivo
    simple_renames: Dict[str, Tuple[str, AstRule]] = {}
    seen_new_imports: Set[str] = set()

    # 1. Revisar imports del archivo
    for imp in ast.imports:
        if imp.is_static:
            # Soportar `import static old.fqn.MEMBER;`
            for old_fqn, rule in type_by_old_fqn.items():
                if imp.fqn.startswith(old_fqn + "."):
                    new_fqn = rule.action["new_fqn"] + imp.fqn[len(old_fqn) :]
                    edits.append(
                        _SpanEdit(
                            start=imp.start,
                            end=imp.end,
                            replacement=f"import static {new_fqn};",
                            hit=RuleHit(
                                rule_id=rule.id,
                                rule_type=rule.type,
                                line=imp.line,
                                summary=f"import static `{imp.fqn}` → `{new_fqn}`",
                            ),
                        )
                    )
                    break
            continue

        # Coincidencia exacta de rename_type en import
        matched_type_rule = type_by_old_fqn.get(imp.fqn)
        if matched_type_rule is not None:
            new_fqn = matched_type_rule.action["new_fqn"]
            old_simple = imp.fqn.rsplit(".", 1)[-1]
            new_simple = new_fqn.rsplit(".", 1)[-1]
            if old_simple != new_simple:
                simple_renames[old_simple] = (new_simple, matched_type_rule)

            # Evitar imports duplicados si el destino ya existía o ya fue emitido
            already_exists = any(
                other.fqn == new_fqn and other.start != imp.start and not other.is_static
                for other in ast.imports
            )
            if already_exists or new_fqn in seen_new_imports:
                end = imp.end
                if end < len(source) and source[end] == "\r":
                    end += 1
                if end < len(source) and source[end] == "\n":
                    end += 1
                edits.append(
                    _SpanEdit(
                        start=imp.start,
                        end=end,
                        replacement="",
                        hit=RuleHit(
                            rule_id=matched_type_rule.id,
                            rule_type=matched_type_rule.type,
                            line=imp.line,
                            summary=f"Eliminado import duplicado `{imp.fqn}` (ya cubierto por `{new_fqn}`)",
                        ),
                    )
                )
            else:
                seen_new_imports.add(new_fqn)
                edits.append(
                    _SpanEdit(
                        start=imp.start,
                        end=imp.end,
                        replacement=f"import {new_fqn};",
                        hit=RuleHit(
                            rule_id=matched_type_rule.id,
                            rule_type=matched_type_rule.type,
                            line=imp.line,
                            summary=f"import `{imp.fqn}` → `{new_fqn}`",
                        ),
                    )
                )
            continue

        # Coincidencia de tipo anidado importado: `import net.minecraft.block.AbstractBlock.Settings;`
        nested_matched = False
        for old_fqn, rule in type_by_old_fqn.items():
            if imp.fqn.startswith(old_fqn + "."):
                new_fqn = rule.action["new_fqn"] + imp.fqn[len(old_fqn) :]
                edits.append(
                    _SpanEdit(
                        start=imp.start,
                        end=imp.end,
                        replacement=f"import {new_fqn};",
                        hit=RuleHit(
                            rule_id=rule.id,
                            rule_type=rule.type,
                            line=imp.line,
                            summary=f"import `{imp.fqn}` → `{new_fqn}`",
                        ),
                    )
                )
                nested_matched = True
                break
        if nested_matched:
            continue

        # Coincidencia de rename_package en import
        for rule in pkg_rules:
            old_pkg = rule.match["old_package"]
            new_pkg = rule.action["new_package"]
            if imp.fqn == old_pkg + ".*" or imp.fqn.startswith(old_pkg + "."):
                new_imp_fqn = new_pkg + imp.fqn[len(old_pkg) :]
                edits.append(
                    _SpanEdit(
                        start=imp.start,
                        end=imp.end,
                        replacement=f"import {new_imp_fqn};",
                        hit=RuleHit(
                            rule_id=rule.id,
                            rule_type=rule.type,
                            line=imp.line,
                            summary=f"import `{imp.fqn}` → `{new_imp_fqn}`",
                        ),
                    )
                )
                break

    # Wildcard imports: si el archivo tiene `import net.minecraft.item.*;`, activar también simple_renames de ese paquete
    for wp in ast.wildcard_packages:
        for old_fqn, rule in type_by_old_fqn.items():
            if "." in old_fqn:
                old_pkg, old_simple = old_fqn.rsplit(".", 1)
                new_simple = rule.action["new_fqn"].rsplit(".", 1)[-1]
                if old_pkg == wp and old_simple != new_simple and old_simple not in simple_renames:
                    simple_renames[old_simple] = (new_simple, rule)

    # 2. Reescribir referencias en el cuerpo del archivo (FQNs y nombres simples de tipos renombrados)
    toks = ast.tokens
    n = len(toks)
    i = ast.header_token_end_idx
    while i < n:
        tok = toks[i]

        # Primero comprobar FQNs explícitos o tipos anidados (`Item.Settings`, `AbstractBlock.Settings`)
        if tok.kind == "IDENT" and i + 2 < n and toks[i + 1].value == ".":
            j = i
            parts = [toks[j].value]
            while j + 2 < n and toks[j + 1].value == "." and toks[j + 2].kind == "IDENT":
                parts.append(toks[j + 2].value)
                j += 2
            dotted = ".".join(parts)

            matched_fqn = False
            # 2a. Coincidencia exacta de FQN en código (ej. `net.minecraft.util.Identifier`)
            for old_fqn, rule in type_by_old_fqn.items():
                if dotted == old_fqn or dotted.startswith(old_fqn + "."):
                    new_dotted = rule.action["new_fqn"] + dotted[len(old_fqn) :]
                    edits.append(
                        _SpanEdit(
                            start=toks[i].start,
                            end=toks[j].end,
                            replacement=new_dotted,
                            hit=RuleHit(
                                rule_id=rule.id,
                                rule_type=rule.type,
                                line=toks[i].line,
                                summary=f"FQN `{dotted}` → `{new_dotted}`",
                            ),
                        )
                    )
                    i = j + 1
                    matched_fqn = True
                    break
            if matched_fqn:
                continue

            # 2b. Tipo anidado mediante clase contenedora importada (ej. `Item.Settings`, `AbstractBlock.Settings.create`)
            if parts[0] in ast.simple_to_fqn and len(parts) >= 2:
                resolved_prefix_2 = f"{ast.simple_to_fqn[parts[0]]}.{parts[1]}"
                nested_rule = type_by_old_fqn.get(resolved_prefix_2)
                if nested_rule is not None:
                    new_nested_fqn = nested_rule.action["new_fqn"]
                    # Forma corta: `Outer.Inner` (últimos 2 segmentos) si Outer ya está importado o siendo renombrado
                    new_parts = new_nested_fqn.split(".")
                    short_nested = ".".join(new_parts[-2:]) if len(new_parts) >= 2 else new_nested_fqn
                    span_end = toks[i + 2].end
                    edits.append(
                        _SpanEdit(
                            start=toks[i].start,
                            end=span_end,
                            replacement=short_nested,
                            hit=RuleHit(
                                rule_id=nested_rule.id,
                                rule_type=nested_rule.type,
                                line=toks[i].line,
                                summary=f"Tipo anidado `{parts[0]}.{parts[1]}` → `{short_nested}`",
                            ),
                        )
                    )
                    i = i + 3
                    continue

            for rule in pkg_rules:
                old_pkg = rule.match["old_package"]
                new_pkg = rule.action["new_package"]
                if dotted.startswith(old_pkg + "."):
                    new_dotted = new_pkg + dotted[len(old_pkg) :]
                    edits.append(
                        _SpanEdit(
                            start=toks[i].start,
                            end=toks[j].end,
                            replacement=new_dotted,
                            hit=RuleHit(
                                rule_id=rule.id,
                                rule_type=rule.type,
                                line=toks[i].line,
                                summary=f"Paquete `{dotted}` → `{new_dotted}`",
                            ),
                        )
                    )
                    i = j + 1
                    matched_fqn = True
                    break
            if matched_fqn:
                continue

        # Renombre de identificador simple de tipo (nunca después de `.`, ni nombre de método en declaración `foo(`)
        if tok.kind == "IDENT" and tok.value in simple_renames:
            prev_val = toks[i - 1].value if i > 0 else ""
            next_val = toks[i + 1].value if i + 1 < n else ""
            # No tocar accesos a miembro (`obj.World`), salvo que sea el propio tipo `new World(...)`
            # Tampoco tocar invocaciones a métodos sin receptor (`Text(...)` que no sea `new Text(...)`)
            is_member_after_dot = prev_val == "."
            is_direct_call_not_ctor = next_val == "(" and prev_val != "new" and prev_val != "@"
            if not is_member_after_dot and not is_direct_call_not_ctor:
                new_simple, rule = simple_renames[tok.value]
                edits.append(
                    _SpanEdit(
                        start=tok.start,
                        end=tok.end,
                        replacement=new_simple,
                        hit=RuleHit(
                            rule_id=rule.id,
                            rule_type=rule.type,
                            line=tok.line,
                            summary=f"Tipo `{tok.value}` → `{new_simple}`",
                        ),
                    )
                )

        i += 1

    return _apply_non_overlapping_edits(source, edits)


def _pass_members_and_patterns(
    source: str,
    ctor_rules: List[AstRule],
    invoc_rules: List[AstRule],
    method_rules: List[AstRule],
    override_rules: List[AstRule],
    field_rules: List[AstRule],
    project_index: Optional["ProjectIndex"] = None,
) -> Tuple[str, List[RuleHit], Set[str], Set[str]]:
    """Pass 2 (iterativo hasta punto fijo): constructores, invocaciones, métodos, overrides y campos."""
    ast = parse_java_file(source, project_index=project_index)
    edits: List[_SpanEdit] = []
    add_imports: Set[str] = set()
    remove_imports: Set[str] = set()

    # 0. rename_override (declaraciones de método sobrescritas en subclases directas o transitivas)
    if override_rules and ast.superclass_fqn:
        for decl in ast.method_decls:
            for rule in override_rules:
                if decl.name != rule.match["method"]:
                    continue
                expected_arity = rule.match.get("arity")
                if expected_arity is not None and decl.arity != expected_arity:
                    continue
                expected_owner = rule.match.get("owner")
                if expected_owner and not ast.owner_matches(ast.superclass_fqn, expected_owner, project_index=project_index):
                    continue
                new_method = rule.action["new_method"]
                if new_method == decl.name:
                    continue
                edits.append(
                    _SpanEdit(
                        start=decl.name_token.start,
                        end=decl.name_token.end,
                        replacement=new_method,
                        hit=RuleHit(
                            rule_id=rule.id,
                            rule_type=rule.type,
                            line=decl.line,
                            summary=f"@Override `{decl.name}(...)` → `{new_method}(...)`",
                        ),
                    )
                )
                add_imports.update(rule.action.get("add_imports", []))
                remove_imports.update(rule.action.get("remove_imports", []))
                break

        # También actualizar llamadas `super.oldMethod(...)` en la misma clase
        for call in ast.method_calls:
            if call.receiver_text != "super":
                continue
            for rule in override_rules:
                if call.method_name != rule.match["method"]:
                    continue
                expected_arity = rule.match.get("arity")
                if expected_arity is not None and len(call.args_texts) != expected_arity:
                    continue
                expected_owner = rule.match.get("owner")
                if expected_owner and not ast.owner_matches(ast.superclass_fqn, expected_owner, project_index=project_index):
                    continue
                new_method = rule.action["new_method"]
                if new_method == call.method_name:
                    continue
                edits.append(
                    _SpanEdit(
                        start=call.method_token.start,
                        end=call.method_token.end,
                        replacement=new_method,
                        hit=RuleHit(
                            rule_id=rule.id,
                            rule_type=rule.type,
                            line=call.line,
                            summary=f"`super.{call.method_name}(...)` → `super.{new_method}(...)`",
                        ),
                    )
                )
                break

    # 1. rewrite_constructor
    for ctor in ast.ctor_calls:
        for rule in ctor_rules:
            expected_owner = rule.match["owner"]
            expected_arity = rule.match.get("arity")
            if expected_arity is not None and len(ctor.args_texts) != expected_arity:
                continue
            if not ast.owner_matches(ctor.type_fqn, expected_owner, project_index=project_index):
                continue
            replacement = _render_template(rule.action["template"], ctor.type_text, ctor.args_texts)
            if replacement == source[ctor.start : ctor.end]:
                continue
            edits.append(
                _SpanEdit(
                    start=ctor.start,
                    end=ctor.end,
                    replacement=replacement,
                    hit=RuleHit(
                        rule_id=rule.id,
                        rule_type=rule.type,
                        line=ctor.line,
                        summary=f"`new {ctor.type_text}(...)` → `{replacement}`",
                    ),
                )
            )
            add_imports.update(rule.action.get("add_imports", []))
            remove_imports.update(rule.action.get("remove_imports", []))
            break

    # 2. rewrite_invocation y rename_method
    for call in ast.method_calls:
        matched_call = False
        for rule in invoc_rules:
            if call.method_name != rule.match["method"]:
                continue
            expected_arity = rule.match.get("arity")
            if expected_arity is not None and len(call.args_texts) != expected_arity:
                continue
            if rule.match.get("static_only") and not call.is_static_like:
                continue
            expected_owner = rule.match.get("owner")
            if expected_owner and not ast.owner_matches(call.receiver_type_fqn, expected_owner, project_index=project_index):
                continue

            replacement = _render_template(rule.action["template"], call.receiver_text, call.args_texts)
            if replacement == source[call.start : call.end]:
                continue
            edits.append(
                _SpanEdit(
                    start=call.start,
                    end=call.end,
                    replacement=replacement,
                    hit=RuleHit(
                        rule_id=rule.id,
                        rule_type=rule.type,
                        line=call.line,
                        summary=f"`{call.receiver_text}.{call.method_name}(...)` → `{replacement}`",
                    ),
                )
            )
            add_imports.update(rule.action.get("add_imports", []))
            remove_imports.update(rule.action.get("remove_imports", []))
            matched_call = True
            break

        if matched_call:
            continue

        for rule in method_rules:
            if call.method_name != rule.match["method"]:
                continue
            expected_arity = rule.match.get("arity")
            if expected_arity is not None and len(call.args_texts) != expected_arity:
                continue
            if rule.match.get("static_only") and not call.is_static_like:
                continue
            expected_owner = rule.match.get("owner")
            if expected_owner and not ast.owner_matches(call.receiver_type_fqn, expected_owner, project_index=project_index):
                continue
            new_method = rule.action["new_method"]
            if new_method == call.method_name:
                continue
            edits.append(
                _SpanEdit(
                    start=call.method_token.start,
                    end=call.method_token.end,
                    replacement=new_method,
                    hit=RuleHit(
                        rule_id=rule.id,
                        rule_type=rule.type,
                        line=call.line,
                        summary=f"Método `.{call.method_name}(...)` → `.{new_method}(...)`",
                    ),
                )
            )
            add_imports.update(rule.action.get("add_imports", []))
            remove_imports.update(rule.action.get("remove_imports", []))
            break

    # 3. rename_field
    for fa in ast.field_accesses:
        for rule in field_rules:
            if fa.field_name != rule.match["field"]:
                continue
            expected_owner = rule.match.get("owner")
            if expected_owner and not ast.owner_matches(fa.receiver_type_fqn, expected_owner, project_index=project_index):
                continue
            new_field = rule.action["new_field"]
            if new_field == fa.field_name:
                continue
            edits.append(
                _SpanEdit(
                    start=fa.field_token.start,
                    end=fa.field_token.end,
                    replacement=new_field,
                    hit=RuleHit(
                        rule_id=rule.id,
                        rule_type=rule.type,
                        line=fa.line,
                        summary=f"Campo `.{fa.field_name}` → `.{new_field}`",
                    ),
                )
            )
            add_imports.update(rule.action.get("add_imports", []))
            break

    updated, hits = _apply_non_overlapping_edits(source, edits)
    return updated, hits, add_imports, remove_imports


def _pass_manual_review_flags(
    source: str,
    rel_path: str,
    flag_rules: List[AstRule],
) -> List[ManualReviewItem]:
    """Pass 3: detecta APIs eliminadas, Mixins frágiles y patrones que requieren revisión manual."""
    if not flag_rules:
        return []

    ast = parse_java_file(source)
    lines = source.splitlines()
    items: List[ManualReviewItem] = []
    seen_keys: Set[Tuple[str, int]] = set()

    def _snippet(line_no: int) -> str:
        if 1 <= line_no <= len(lines):
            return lines[line_no - 1].strip()[:120]
        return ""

    def _emit(rule: AstRule, line_no: int) -> None:
        key = (rule.id, line_no)
        if key in seen_keys:
            return
        seen_keys.add(key)
        items.append(
            ManualReviewItem(
                severity=rule.severity,
                category=str(rule.action.get("category", "manual-review")),
                rel_path=rel_path,
                line=line_no,
                rule_id=rule.id,
                reason=str(rule.action["reason"]),
                suggestion=str(rule.action.get("suggestion", "")),
                snippet=_snippet(line_no),
            )
        )

    for rule in flag_rules:
        m = rule.match

        # 1. Coincidencia por anotación (ej. @Mixin con target_regex opcional, @Redirect)
        if "annotation" in m:
            expected_ann = m["annotation"]
            target_re = re.compile(m["target_regex"]) if "target_regex" in m else None
            for ann in ast.annotations:
                if ast.owner_matches(ann.resolved_fqn, expected_ann) or ann.name == expected_ann.rsplit(".", 1)[-1]:
                    if target_re is None or target_re.search(ann.raw_args):
                        _emit(rule, ann.line)

        # 2. Coincidencia por uso/importación de tipo eliminado (ej. FuelRegistry, CompostingChanceRegistry)
        if "type_fqn" in m:
            expected_type = m["type_fqn"]
            for imp in ast.imports:
                if imp.fqn == expected_type or imp.fqn.startswith(expected_type + "."):
                    _emit(rule, imp.line)
            # También detectar uso FQN sin import
            if expected_type in source:
                for tok_idx, tok in enumerate(ast.tokens):
                    if tok.value == expected_type.split(".")[0]:
                        # Verificar secuencia FQN en tokens
                        parts = expected_type.split(".")
                        end_idx = tok_idx + 2 * len(parts) - 2
                        if end_idx < len(ast.tokens):
                            candidate = "".join(t.value for t in ast.tokens[tok_idx : end_idx + 1])
                            if candidate == expected_type and tok.line not in {imp.line for imp in ast.imports}:
                                _emit(rule, tok.line)

        # 3. Coincidencia por llamada a método legacy (ej. ItemStack#getNbt)
        if "method" in m:
            expected_method = m["method"]
            expected_owner = m.get("owner")
            for call in ast.method_calls:
                if call.method_name != expected_method:
                    continue
                if expected_owner and not ast.owner_matches(call.receiver_type_fqn, expected_owner):
                    continue
                _emit(rule, call.line)

    return items


def transform_java_source(
    source: str,
    rel_path: str,
    rules: List[AstRule],
    max_passes: int = 8,
    project_index: Optional["ProjectIndex"] = None,
    translate_mixins: bool = False,
    inject_registry_keys: bool = False,
    unobfuscated_target: bool = False,
) -> Tuple[str, List[RuleHit], List[ManualReviewItem]]:
    """Ejecuta el pipeline AST determinista completo sobre un archivo fuente Java."""
    pkg_rules = [r for r in rules if r.type == "rename_package"]
    type_rules = [r for r in rules if r.type == "rename_type"]
    ctor_rules = [r for r in rules if r.type == "rewrite_constructor"]
    invoc_rules = [r for r in rules if r.type == "rewrite_invocation"]
    method_rules = [r for r in rules if r.type == "rename_method"]
    override_rules = [r for r in rules if r.type == "rename_override"]
    field_rules = [r for r in rules if r.type == "rename_field"]
    flag_rules = [r for r in rules if r.type == "flag_manual_review"]

    all_hits: List[RuleHit] = []
    current = source

    # Pass 1: paquetes y tipos (atómico)
    current, hits_p1 = _pass_packages_and_types(current, pkg_rules, type_rules)
    all_hits.extend(hits_p1)

    # Pass 2: constructores, invocaciones, métodos, overrides y campos (punto fijo para cadenas encadenadas)
    pending_add_imports: Set[str] = set()
    pending_remove_imports: Set[str] = set()

    for _ in range(max_passes):
        updated, hits_p2, add_imp, rem_imp = _pass_members_and_patterns(
            current,
            ctor_rules,
            invoc_rules,
            method_rules,
            override_rules,
            field_rules,
            project_index=project_index,
        )
        pending_add_imports.update(add_imp)
        pending_remove_imports.update(rem_imp)
        if not hits_p2 or updated == current:
            break
        all_hits.extend(hits_p2)
        current = updated
        if add_imp or rem_imp:
            current = _ensure_imports(current, add_imp, rem_imp)
            pending_add_imports.clear()
            pending_remove_imports.clear()

    # Pass 2.4: reescrituras estructurales (inyección .registryKey / .setId en MC >= 1.21.2)
    if inject_registry_keys:
        current, reg_hits, reg_imports = inject_registry_keys_1212(current, unobfuscated=unobfuscated_target)
        all_hits.extend(reg_hits)
        pending_add_imports.update(reg_imports)

    # Pass 2.5: traducción determinista de descriptores JVM y targets dentro de @Mixin/@Inject/@Redirect/@At
    if translate_mixins:
        current, mixin_hits = translate_mixin_descriptors(current, rules)
        all_hits.extend(mixin_hits)

    # Gestionar imports añadidos/eliminados + limpieza segura de duplicados/obsoletos
    if pending_add_imports or pending_remove_imports:
        current = _ensure_imports(current, pending_add_imports, pending_remove_imports)
    current = clean_unused_and_duplicate_imports(current)

    # Pass 3: banderas de revisión manual sobre el AST resultante
    manual_reviews = _pass_manual_review_flags(current, rel_path, flag_rules)

    return current, all_hits, manual_reviews
