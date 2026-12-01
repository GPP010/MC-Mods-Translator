from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from mc_migrator.phase2_ast.java_model import parse_java_file
from mc_migrator.phase2_ast.transformer import _ensure_imports
from mc_migrator.platform_utils import get_loom_cache_dirs, to_posix_rel, write_utf8_text
from mc_migrator.reporting.models import BuildError, FileChange, RuleHit, make_unified_diff


MISSING_CLASS_RE = re.compile(r"symbol:\s+class\s+([A-Za-z_][A-Za-z0-9_]*)")
MISSING_PKG_RE = re.compile(r"package\s+([A-Za-z0-9_.]+)\s+does not exist")

COMMON_OVERRIDE_FIXES: Dict[str, str] = {
    "useOnBlock": "useOn",
    "appendTooltip": "appendHoverText",
    "postHit": "hurtEnemy",
    "postMine": "mineBlock",
    "finishUsing": "finishUsingItem",
    "hasGlint": "isFoil",
    "onUse": "useWithoutItem",
    "onUseWithItem": "useItemOn",
    "onPlaced": "setPlacedBy",
    "getOutlineShape": "getShape",
    "appendProperties": "createBlockStateDefinition",
    "readNbt": "loadAdditional",
    "writeNbt": "saveAdditional",
    "shouldPause": "isPauseScreen",
    "close": "onClose",
}

# Clases clave de Minecraft 26.x para resolución rápida de imports faltantes
BUILTIN_TARGET_CLASS_INDEX: Dict[str, str] = {
    "Identifier": "net.minecraft.resources.Identifier",
    "ResourceKey": "net.minecraft.resources.ResourceKey",
    "Registry": "net.minecraft.core.Registry",
    "BuiltInRegistries": "net.minecraft.core.registries.BuiltInRegistries",
    "Registries": "net.minecraft.core.registries.Registries",
    "DataComponents": "net.minecraft.core.component.DataComponents",
    "DataComponentType": "net.minecraft.core.component.DataComponentType",
    "CustomData": "net.minecraft.world.item.component.CustomData",
    "Item": "net.minecraft.world.item.Item",
    "Items": "net.minecraft.world.item.Items",
    "ItemStack": "net.minecraft.world.item.ItemStack",
    "BlockItem": "net.minecraft.world.item.BlockItem",
    "CreativeModeTab": "net.minecraft.world.item.CreativeModeTab",
    "CreativeModeTabs": "net.minecraft.world.item.CreativeModeTabs",
    "UseOnContext": "net.minecraft.world.item.context.UseOnContext",
    "Block": "net.minecraft.world.level.block.Block",
    "Blocks": "net.minecraft.world.level.block.Blocks",
    "BlockBehaviour": "net.minecraft.world.level.block.state.BlockBehaviour",
    "BlockState": "net.minecraft.world.level.block.state.BlockState",
    "BlockEntity": "net.minecraft.world.level.block.entity.BlockEntity",
    "Level": "net.minecraft.world.level.Level",
    "ServerLevel": "net.minecraft.server.level.ServerLevel",
    "BlockPos": "net.minecraft.core.BlockPos",
    "Direction": "net.minecraft.core.Direction",
    "Player": "net.minecraft.world.entity.player.Player",
    "ServerPlayer": "net.minecraft.server.level.ServerPlayer",
    "LivingEntity": "net.minecraft.world.entity.LivingEntity",
    "Entity": "net.minecraft.world.entity.Entity",
    "InteractionHand": "net.minecraft.world.InteractionHand",
    "InteractionResult": "net.minecraft.world.InteractionResult",
    "Component": "net.minecraft.network.chat.Component",
    "MutableComponent": "net.minecraft.network.chat.MutableComponent",
    "ChatFormatting": "net.minecraft.ChatFormatting",
    "CompoundTag": "net.minecraft.nbt.CompoundTag",
    "GuiGraphics": "net.minecraft.client.gui.GuiGraphics",
    "Minecraft": "net.minecraft.client.Minecraft",
    "SoundType": "net.minecraft.world.level.block.SoundType",
    "SoundEvents": "net.minecraft.sounds.SoundEvents",
    "SoundSource": "net.minecraft.sounds.SoundSource",
}


def build_class_index(extra_fqns: Optional[List[str]] = None, scan_loom_jars: bool = False) -> Dict[str, Set[str]]:
    """Construye un índice `SimpleName -> {fqn, ...}` para resolver imports faltantes sin LLM."""
    index: Dict[str, Set[str]] = {k: {v} for k, v in BUILTIN_TARGET_CLASS_INDEX.items()}
    for fqn in extra_fqns or []:
        if "." in fqn:
            simple = fqn.rsplit(".", 1)[-1]
            index.setdefault(simple, set()).add(fqn)

    if scan_loom_jars:
        for loom_dir in get_loom_cache_dirs():
            for jar_file in sorted(loom_dir.rglob("*.jar"))[:12]:
                if "sources" in jar_file.name or "javadoc" in jar_file.name:
                    continue
                try:
                    with zipfile.ZipFile(jar_file, "r") as zf:
                        for entry in zf.namelist():
                            if not entry.endswith(".class") or "$" in entry:
                                continue
                            if not entry.startswith(("net/minecraft/", "net/fabricmc/")):
                                continue
                            fqn = entry[:-6].replace("/", ".")
                            simple = fqn.rsplit(".", 1)[-1]
                            index.setdefault(simple, set()).add(fqn)
                except (OSError, zipfile.BadZipFile):
                    continue
    return index


def apply_deterministic_javac_fixes(
    project_root: Path,
    errors: List[BuildError],
    class_index: Optional[Dict[str, Set[str]]] = None,
    dry_run: bool = False,
) -> List[FileChange]:
    """Aplica reparaciones 100% deterministas a partir de errores reales de `javac` (sin LLM).

    Repara:
      1. `cannot find symbol: class X` -> inyecta `import <fqn>;` si es unívoco.
      2. `package X does not exist` en línea de `import` -> elimina import huérfano o corrige al nuevo paquete.
      3. `method does not override or implement a method from a supertype` -> corrige nombre de `@Override` conocido.
    """
    idx = class_index if class_index is not None else build_class_index()

    errors_by_file: Dict[str, List[BuildError]] = {}
    for err in errors:
        if err.category == "javac" and err.rel_path:
            errors_by_file.setdefault(err.rel_path, []).append(err)

    changes: List[FileChange] = []

    for rel_path, file_errors in errors_by_file.items():
        file_path = (project_root / rel_path).resolve()
        if not file_path.exists() or not file_path.is_file():
            continue

        original = file_path.read_text(encoding="utf-8", errors="replace")
        current = original
        hits: List[RuleHit] = []
        summary: List[str] = []
        add_imports: Set[str] = set()
        remove_imports: Set[str] = set()

        ast = parse_java_file(current)
        body_idents = {t.value for t in ast.tokens[ast.header_token_end_idx :] if t.kind == "IDENT"}
        lines = current.splitlines()

        for err in file_errors:
            # 1. Falta clase (`cannot find symbol: class Foo`)
            cm = MISSING_CLASS_RE.search(err.details or "")
            if cm:
                missing_cls = cm.group(1)
                cands = idx.get(missing_cls, set())
                if len(cands) == 1:
                    target_fqn = next(iter(cands))
                    if target_fqn not in {imp.fqn for imp in ast.imports}:
                        add_imports.add(target_fqn)
                        msg = f"Auto-fix javac: añadido `import {target_fqn};` para clase faltante `{missing_cls}`"
                        summary.append(msg)
                        hits.append(RuleHit("javac-autofix-import", "javac_autofix", err.line or 1, msg))
                continue

            # 2. Paquete inexistente en línea `import ...;`
            pm = MISSING_PKG_RE.search(err.message)
            if pm and err.line and 1 <= err.line <= len(lines):
                raw_line = lines[err.line - 1].strip()
                im = re.match(r"^import\s+(?:static\s+)?([A-Za-z0-9_.*]+)\s*;$", raw_line)
                if im:
                    broken_fqn = im.group(1)
                    simple = broken_fqn.rsplit(".", 1)[-1]
                    remove_imports.add(broken_fqn)
                    if simple in body_idents:
                        cands = idx.get(simple, set())
                        if len(cands) == 1:
                            new_fqn = next(iter(cands))
                            add_imports.add(new_fqn)
                            msg = f"Auto-fix javac: import roto `{broken_fqn}` → `{new_fqn}`"
                        else:
                            msg = f"Auto-fix javac: eliminado import roto `{broken_fqn}`"
                    else:
                        msg = f"Auto-fix javac: eliminado import huérfano no usado `{broken_fqn}`"
                    summary.append(msg)
                    hits.append(RuleHit("javac-autofix-broken-import", "javac_autofix", err.line, msg))
                continue

            # 3. `@Override` con nombre obsoleto
            if "does not override or implement a method from a supertype" in err.message and err.line:
                # Buscar el nombre del método en err.line o err.line + 1
                for offset in (0, 1):
                    ln_idx = err.line - 1 + offset
                    if 0 <= ln_idx < len(lines):
                        m_decl = re.search(r"\b([a-z][A-Za-z0-9_]*)\s*\(", lines[ln_idx])
                        if m_decl and m_decl.group(1) in COMMON_OVERRIDE_FIXES:
                            old_m = m_decl.group(1)
                            new_m = COMMON_OVERRIDE_FIXES[old_m]
                            lines[ln_idx] = re.sub(rf"\b{re.escape(old_m)}\s*\(", f"{new_m}(", lines[ln_idx], count=1)
                            current = "\n".join(lines) + ("\n" if original.endswith("\n") else "")
                            msg = f"Auto-fix javac: `@Override {old_m}(...)` → `{new_m}(...)`"
                            summary.append(msg)
                            hits.append(RuleHit("javac-autofix-override", "javac_autofix", ln_idx + 1, msg))
                            break

        if add_imports or remove_imports:
            current = _ensure_imports(current, add_imports, remove_imports)

        if current != original:
            norm_rel = to_posix_rel(file_path, project_root)
            if not dry_run:
                write_utf8_text(file_path, current)
            changes.append(
                FileChange(
                    phase="phase3_autofix",
                    rel_path=norm_rel,
                    summary=list(dict.fromkeys(summary)),
                    diff=make_unified_diff(original, current, norm_rel),
                    rules_applied=hits,
                    applied=not dry_run,
                )
            )

    return changes
