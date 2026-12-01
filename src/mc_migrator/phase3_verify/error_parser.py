from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional

from mc_migrator.reporting.models import BuildError


JAVAC_ERROR_RE = re.compile(
    r"^(?P<file>[^\s:]+\.java):(?P<line>\d+)(?::(?P<col>\d+))?:\s+error:\s+(?P<msg>.+)$"
)

MIXIN_ERROR_RE = re.compile(
    r"(InvalidMixinException|MixinApplyError|@Mixin|@Inject|@Redirect|Unable to locate obfuscation mapping|Critical injection failure)",
    re.IGNORECASE,
)

GRADLE_FAIL_RE = re.compile(
    r"^(?:>\s+|Caused by:\s+)(.*(?:Could not resolve|Unsupported class file major version|requires Java|Failed to find|plugin.*not found).*)$",
    re.IGNORECASE,
)


def _deterministic_hint(message: str, details: str) -> str:
    combined = f"{message} {details}"
    if "ResourceLocation" in combined:
        return "En MC 26.1+ `ResourceLocation` fue renombrado a `net.minecraft.resources.Identifier`."
    if "yarn" in combined.lower() or "officialMojangMappings" in combined:
        return "MC 26.1+ es desofuscado nativamente; elimina cualquier dependencia `mappings` en build.gradle."
    if "modImplementation" in combined:
        return "Con Fabric Loom 1.15+/1.17 desofuscado usa `implementation` en lugar de `modImplementation`."
    if "Unsupported class file major version" in combined or "requires Java" in combined:
        return "Minecraft 26.3 y Gradle 9.6 requieren JDK 25 en `JAVA_HOME`."
    if "CompostingChanceRegistry" in combined or "FuelRegistry" in combined:
        return "Este registro de Fabric API fue eliminado en 26.3; migrar a Data Components / registros vanilla."
    if "getNbt" in combined or "NbtCompound" in combined:
        return "Migrar NBT legacy de ItemStack a `DataComponents` (`net.minecraft.core.component.DataComponents`)."
    if "Mixin" in combined or "@Inject" in combined or "@Redirect" in combined:
        return "Verificar que los targets de Mixin usen nombres oficiales de Mojang (sin Yarn) y `compatibilityLevel: JAVA_25`."
    return ""


def parse_build_output(log_text: str, project_root: Optional[Path] = None) -> List[BuildError]:
    """Parsea la salida de `./gradlew build` en errores estructurados de javac, Mixin y Gradle."""
    lines = log_text.splitlines()
    errors: List[BuildError] = []
    seen = set()

    def _rel(raw_path: str) -> str:
        if project_root is not None:
            try:
                p = Path(raw_path).resolve()
                return str(p.relative_to(project_root.resolve()))
            except ValueError:
                return raw_path
        return raw_path

    i = 0
    while i < len(lines):
        line = lines[i]

        # 1. Errores estándar de javac
        m = JAVAC_ERROR_RE.match(line.strip())
        if m:
            rel_path = _rel(m.group("file"))
            line_no = int(m.group("line"))
            col_no = int(m.group("col")) if m.group("col") else None
            msg = m.group("msg").strip()

            detail_lines: List[str] = []
            j = i + 1
            while j < len(lines) and j <= i + 5:
                nxt = lines[j]
                if JAVAC_ERROR_RE.match(nxt.strip()) or nxt.startswith("> Task ") or not nxt.strip():
                    break
                if nxt.startswith(" ") or nxt.strip().startswith(("symbol:", "location:", "^")):
                    detail_lines.append(nxt.rstrip())
                    j += 1
                else:
                    break

            details = "\n".join(detail_lines)
            key = ("javac", rel_path, line_no, msg)
            if key not in seen:
                seen.add(key)
                errors.append(
                    BuildError(
                        category="javac",
                        rel_path=rel_path,
                        line=line_no,
                        column=col_no,
                        message=msg,
                        details=details,
                        hint=_deterministic_hint(msg, details),
                    )
                )
            i = j
            continue

        # 2. Errores de Mixin
        if MIXIN_ERROR_RE.search(line):
            msg = line.strip()
            key = ("mixin", None, None, msg[:120])
            if key not in seen:
                seen.add(key)
                errors.append(
                    BuildError(
                        category="mixin",
                        rel_path=None,
                        line=None,
                        column=None,
                        message=msg,
                        hint=_deterministic_hint(msg, ""),
                    )
                )
            i += 1
            continue

        # 3. Errores de configuración Gradle / Loom / JVM
        gm = GRADLE_FAIL_RE.match(line.strip())
        if gm:
            msg = gm.group(1).strip()
            key = ("gradle", None, None, msg[:120])
            if key not in seen:
                seen.add(key)
                errors.append(
                    BuildError(
                        category="gradle",
                        rel_path=None,
                        line=None,
                        column=None,
                        message=msg,
                        hint=_deterministic_hint(msg, ""),
                    )
                )

        i += 1

    return errors
