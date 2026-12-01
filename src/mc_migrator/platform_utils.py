from __future__ import annotations

import os
import platform
import string
import sys
from pathlib import Path
from typing import List, Optional


def is_windows() -> bool:
    return os.name == "nt" or sys.platform.startswith("win")


def is_macos() -> bool:
    return sys.platform == "darwin"


def is_linux() -> bool:
    return sys.platform.startswith("linux")


def get_os_label() -> str:
    if is_windows():
        return f"Windows ({platform.release()})"
    if is_macos():
        return f"macOS ({platform.mac_ver()[0] or platform.release()})"
    return f"Linux ({platform.release()})"


def get_app_cache_dir() -> Path:
    """Devuelve el directorio de caché estándar según el sistema operativo (macOS/Windows/Linux)."""
    if is_windows():
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        path = base / "mc-migrator" / "cache"
    elif is_macos():
        path = Path.home() / "Library" / "Caches" / "mc-migrator"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
        path = base / "mc-migrator"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_gradle_user_home() -> Path:
    """Devuelve GRADLE_USER_HOME o ~/.gradle en macOS/Windows/Linux."""
    env_home = os.environ.get("GRADLE_USER_HOME")
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".gradle").resolve()


def get_loom_cache_dirs() -> List[Path]:
    """Busca directorios de caché de Fabric Loom existentes en el equipo."""
    gradle_home = get_gradle_user_home()
    candidates = [
        gradle_home / "caches" / "fabric-loom",
        gradle_home / "caches" / "modules-2" / "files-2.1" / "net.fabricmc",
    ]
    return [p for p in candidates if p.is_dir()]


def get_windows_drives() -> List[Path]:
    """En Windows devuelve las unidades disponibles (`C:\\`, `D:\\`, ...); en Unix devuelve `[/]`."""
    if not is_windows():
        return [Path("/")]
    drives: List[Path] = []
    for letter in string.ascii_uppercase:
        drive = Path(f"{letter}:\\")
        if drive.exists():
            drives.append(drive)
    return drives or [Path.home().anchor and Path(Path.home().anchor) or Path("C:\\")]


def java_executable_in_home(java_home: Path) -> Path:
    exe = "java.exe" if is_windows() else "java"
    return java_home.resolve() / "bin" / exe


def gradlew_script_name() -> str:
    return "gradlew.bat" if is_windows() else "gradlew"


def to_posix_rel(path: Path, root: Path) -> str:
    """Convierte una ruta relativa a formato POSIX (`/`) uniforme entre Windows, macOS y Linux."""
    return path.resolve().relative_to(root.resolve()).as_posix()


def write_utf8_text(path: Path, content: str) -> None:
    """Escribe UTF-8 con LF uniforme compatible con Python 3.9+ en Windows, macOS y Linux."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)


def clean_dragged_path(raw: str) -> Path:
    """Limpia rutas pegadas o arrastradas al terminal en Windows, macOS y Linux."""
    text = raw.strip()
    if (text.startswith('"') and text.endswith('"')) or (text.startswith("'") and text.endswith("'")):
        text = text[1:-1]
    # En macOS/Linux al arrastrar carpetas el terminal escapa espacios con `\ `
    # En Windows `\` es separador de carpetas: NO desescapar backslashes en Windows
    if not is_windows():
        import re
        text = re.sub(r"\\([ '\"()&;])", r"\1", text)
    return Path(text).expanduser().resolve()
