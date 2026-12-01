from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Tuple


MC_VERSION_RE = re.compile(r"^(\d+)\.(\d+)(?:\.(\d+))?$")


@dataclass(frozen=True)
class McVersion:
    """Representa y ordena versiones de Minecraft Java Edition (tanto 1.x.y como 26.x)."""

    major: int
    minor: int
    patch: int = 0
    raw: str = ""

    def __post_init__(self) -> None:
        if not self.raw:
            object.__setattr__(
                self,
                "raw",
                f"{self.major}.{self.minor}" if self.patch == 0 else f"{self.major}.{self.minor}.{self.patch}",
            )

    def __str__(self) -> str:
        return self.raw

    @property
    def sort_key(self) -> Tuple[int, int, int]:
        return (self.major, self.minor, self.patch)

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, McVersion):
            return NotImplemented
        return self.sort_key < other.sort_key

    def __le__(self, other: object) -> bool:
        if not isinstance(other, McVersion):
            return NotImplemented
        return self.sort_key <= other.sort_key

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, McVersion):
            return NotImplemented
        return self.sort_key > other.sort_key

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, McVersion):
            return NotImplemented
        return self.sort_key >= other.sort_key

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, McVersion):
            return NotImplemented
        return self.sort_key == other.sort_key

    def __hash__(self) -> int:
        return hash(self.sort_key)

    @classmethod
    def parse(cls, value: str) -> "McVersion":
        cleaned = value.strip()
        # Quitar prefijos de rango de fabric.mod.json como "~1.21.1", ">=1.20.4"
        cleaned = re.sub(r"^[~^>=<]+", "", cleaned).strip()
        # Quitar sufijos como "-rc1" o "+build.3" si aparecieran
        cleaned = re.split(r"[-+ ]", cleaned, maxsplit=1)[0]
        m = MC_VERSION_RE.match(cleaned)
        if not m:
            raise ValueError(
                f"Versión de Minecraft no válida: {value!r}. "
                "Usa un formato como `1.20.2`, `1.21.4` o `26.3`."
            )
        major = int(m.group(1))
        minor = int(m.group(2))
        patch = int(m.group(3)) if m.group(3) is not None else 0
        return cls(major=major, minor=minor, patch=patch, raw=cleaned)

    @classmethod
    def try_parse(cls, value: Optional[str]) -> Optional["McVersion"]:
        if not value:
            return None
        try:
            return cls.parse(value)
        except ValueError:
            return None


MIN_SUPPORTED_VERSION = McVersion.parse("1.20.2")
V_1_20_5 = McVersion.parse("1.20.5")
V_1_21 = McVersion.parse("1.21")
V_1_21_2 = McVersion.parse("1.21.2")
V_26_1 = McVersion.parse("26.1")
V_26_3 = McVersion.parse("26.3")


def ensure_supported_target(version_str: str) -> McVersion:
    """Valida que la versión objetivo sea >= 1.20.2."""
    ver = McVersion.parse(version_str)
    if ver < MIN_SUPPORTED_VERSION:
        raise ValueError(
            f"La versión objetivo `{ver}` es anterior al mínimo soportado (`{MIN_SUPPORTED_VERSION}`). "
            "Escoge cualquier versión desde `1.20.2` en adelante."
        )
    return ver


def version_in_range(
    target: McVersion,
    min_target: Optional[str] = None,
    max_target: Optional[str] = None,
) -> bool:
    """Comprueba si `target` cumple [min_target, max_target) (min inclusivo, max exclusivo)."""
    if min_target is not None and target < McVersion.parse(min_target):
        return False
    if max_target is not None and target >= McVersion.parse(max_target):
        return False
    return True
