from __future__ import annotations

import re
from typing import List, Set, Tuple

from mc_migrator.phase2_ast.java_model import parse_java_file
from mc_migrator.reporting.models import RuleHit


def inject_registry_keys_1212(
    source: str,
    unobfuscated: bool,
) -> Tuple[str, List[RuleHit], Set[str]]:
    """Inyecta `.registryKey(...)` (1.21.2-1.21.11 Yarn) o `.setId(...)` (26.1+ Official) en registros inline.

    Ejemplo:
      Registry.register(BuiltInRegistries.ITEM, blockId, new BlockItem(RUBY_BLOCK, new Item.Properties()))
      ->
      Registry.register(BuiltInRegistries.ITEM, blockId, new BlockItem(RUBY_BLOCK, new Item.Properties().setId(ResourceKey.create(Registries.ITEM, blockId))))
    """
    ast = parse_java_file(source)
    edits: List[Tuple[int, int, str, RuleHit]] = []
    add_imports: Set[str] = set()

    for call in ast.method_calls:
        if call.method_name != "register" or len(call.args_texts) != 3:
            continue
        if not (call.receiver_text in ("Registry", "net.minecraft.core.Registry", "net.minecraft.registry.Registry")):
            continue

        reg_arg, id_arg, val_arg = call.args_texts
        val_start, val_end = call.args_spans[2]

        # Determinar si es registro de ITEM o BLOCK
        reg_kind = None
        if re.search(r"\b(?:BuiltInRegistries|Registries)\.ITEM\b", reg_arg):
            reg_kind = "ITEM"
        elif re.search(r"\b(?:BuiltInRegistries|Registries)\.BLOCK\b", reg_arg):
            reg_kind = "BLOCK"
        if not reg_kind:
            continue

        # Si ya tiene .registryKey( o .setId(, no tocar
        if ".registryKey(" in val_arg or ".setId(" in val_arg:
            continue

        if unobfuscated:
            key_expr = f".setId(ResourceKey.create(Registries.{reg_kind}, {id_arg}))"
            if reg_kind == "ITEM":
                target_pat = re.compile(r"(new\s+Item\.Properties\s*\(\s*\))")
            else:
                target_pat = re.compile(r"(BlockBehaviour\.Properties\.(?:of|ofFullCopy)\s*\([^)]*\))")
            new_val, count = target_pat.subn(rf"\1{key_expr}", val_arg, count=1)
            if count > 0:
                add_imports.add("net.minecraft.resources.ResourceKey")
                add_imports.add("net.minecraft.core.registries.Registries")
                edits.append(
                    (
                        val_start,
                        val_end,
                        new_val,
                        RuleHit(
                            rule_id="structural-inject-set-id-1212",
                            rule_type="structural",
                            line=call.line,
                            summary=f"Inyectado `.setId(ResourceKey.create(Registries.{reg_kind}, {id_arg}))` (requisito MC >= 1.21.2)",
                        ),
                    )
                )
        else:
            key_expr = f".registryKey(RegistryKey.of(RegistryKeys.{reg_kind}, {id_arg}))"
            if reg_kind == "ITEM":
                target_pat = re.compile(r"(new\s+Item\.Settings\s*\(\s*\))")
            else:
                target_pat = re.compile(r"(AbstractBlock\.Settings\.(?:create|copy)\s*\([^)]*\))")
            new_val, count = target_pat.subn(rf"\1{key_expr}", val_arg, count=1)
            if count > 0:
                add_imports.add("net.minecraft.registry.RegistryKey")
                add_imports.add("net.minecraft.registry.RegistryKeys")
                edits.append(
                    (
                        val_start,
                        val_end,
                        new_val,
                        RuleHit(
                            rule_id="structural-inject-registry-key-1212",
                            rule_type="structural",
                            line=call.line,
                            summary=f"Inyectado `.registryKey(RegistryKey.of(RegistryKeys.{reg_kind}, {id_arg}))` (requisito MC >= 1.21.2)",
                        ),
                    )
                )

    if not edits:
        return source, [], set()

    out = source
    for s, e, repl, _ in reversed(edits):
        out = out[:s] + repl + out[e:]
    return out, [e[3] for e in edits], add_imports


def clean_unused_and_duplicate_imports(source: str) -> str:
    """Elimina imports duplicados exactos y declaraciones de clases legacy reemplazadas ya no usadas en el cuerpo."""
    ast = parse_java_file(source)
    if not ast.imports:
        return source

    # Identificadores presentes en el cuerpo del archivo (después de la sección de imports)
    body_idents = {tok.value for tok in ast.tokens[ast.header_token_end_idx :] if tok.kind == "IDENT"}

    obsolete_removable_fqns = {
        "net.fabricmc.fabric.api.item.v1.FabricItemSettings",
        "net.fabricmc.fabric.api.object.builder.v1.block.FabricBlockSettings",
    }

    seen_imports: Set[Tuple[bool, str]] = set()
    remove_spans: List[Tuple[int, int]] = []

    for imp in ast.imports:
        key = (imp.is_static, imp.fqn)
        should_remove = False
        if key in seen_imports:
            should_remove = True
        else:
            seen_imports.add(key)
            if not imp.is_static and not imp.is_wildcard and imp.fqn in obsolete_removable_fqns:
                simple = imp.fqn.rsplit(".", 1)[-1]
                if simple not in body_idents:
                    should_remove = True

        if should_remove:
            end = imp.end
            if end < len(source) and source[end] == "\r":
                end += 1
            if end < len(source) and source[end] == "\n":
                end += 1
            remove_spans.append((imp.start, end))

    if not remove_spans:
        return source

    out = source
    for s, e in reversed(remove_spans):
        out = out[:s] + out[e:]
    return out
