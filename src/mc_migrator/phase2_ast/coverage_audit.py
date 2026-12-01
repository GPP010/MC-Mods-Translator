from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Set

from mc_migrator.phase2_ast.java_model import parse_java_file


# Prefijos exclusivos de Yarn que NO existen en Minecraft 26.1+ oficial
YARN_ONLY_PACKAGE_PREFIXES = (
    "net.minecraft.item.",
    "net.minecraft.block.",
    "net.minecraft.entity.",
    "net.minecraft.text.",
    "net.minecraft.screen.",
    "net.minecraft.sound.",
    "net.minecraft.fluid.",
    "net.minecraft.particle.",
    "net.minecraft.enchantment.",
    "net.minecraft.state.",
    "net.minecraft.component.",
    "net.minecraft.registry.",
    "net.minecraft.world.World",
    "net.minecraft.world.BlockView",
    "net.minecraft.world.WorldView",
    "net.minecraft.world.WorldAccess",
    "net.minecraft.world.chunk.",
    "net.minecraft.world.biome.",
    "net.minecraft.server.world.",
    "net.minecraft.server.command.",
    "net.minecraft.client.render.",
    "net.minecraft.client.font.",
    "net.minecraft.client.gui.screen.",
    "net.minecraft.client.gui.widget.",
    "net.minecraft.client.gui.DrawContext",
    "net.minecraft.client.option.",
    "net.minecraft.client.world.",
    "net.minecraft.client.util.math.",
    "net.minecraft.util.Identifier",
    "net.minecraft.util.Hand",
    "net.minecraft.util.ActionResult",
    "net.minecraft.util.Formatting",
    "net.minecraft.util.math.",
    "net.minecraft.util.hit.",
    "net.minecraft.util.shape.",
    "net.minecraft.resources.ResourceLocation",
)


@dataclass
class CoverageReport:
    total_mc_imports: int = 0
    translated_or_valid_imports: int = 0
    unmapped_imports: Dict[str, List[str]] = field(default_factory=dict)  # fqn -> [rel_path, ...]
    coverage_percent: float = 100.0


def audit_translation_coverage(
    files_content: Dict[str, str],
    unobfuscated_target: bool,
) -> CoverageReport:
    """Audita qué porcentaje de imports `net.minecraft.*` quedaron traducidos vs sin mapear."""
    rep = CoverageReport()
    if not unobfuscated_target:
        # En versiones < 26.1 con Yarn, todos los imports Yarn siguen siendo válidos
        for rel_path, content in files_content.items():
            ast = parse_java_file(content)
            for imp in ast.imports:
                if imp.fqn.startswith("net.minecraft."):
                    rep.total_mc_imports += 1
                    rep.translated_or_valid_imports += 1
        rep.coverage_percent = 100.0
        return rep

    unmapped_by_fqn: Dict[str, Set[str]] = {}
    for rel_path, content in files_content.items():
        ast = parse_java_file(content)
        for imp in ast.imports:
            if not imp.fqn.startswith("net.minecraft."):
                continue
            rep.total_mc_imports += 1
            if imp.fqn.startswith(YARN_ONLY_PACKAGE_PREFIXES):
                unmapped_by_fqn.setdefault(imp.fqn, set()).add(rel_path)
            else:
                rep.translated_or_valid_imports += 1

    rep.unmapped_imports = {k: sorted(v) for k, v in sorted(unmapped_by_fqn.items())}
    if rep.total_mc_imports > 0:
        rep.coverage_percent = round(100.0 * rep.translated_or_valid_imports / rep.total_mc_imports, 1)
    else:
        rep.coverage_percent = 100.0
    return rep
