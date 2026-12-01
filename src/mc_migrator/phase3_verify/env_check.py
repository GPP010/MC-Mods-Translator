from __future__ import annotations

import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import Optional


@dataclass
class EnvironmentStatus:
    python_version: str
    git_available: bool
    git_version: Optional[str]
    java_available: bool
    java_raw_version: Optional[str]
    java_major: Optional[int]
    gradle_available: bool


def parse_java_major(version_output: str) -> Optional[int]:
    """Extrae la versión mayor de Java a partir de `java -version` (soporta 1.8 y 11/17/21/25)."""
    m = re.search(r'version\s+"(\d+)(?:\.(\d+))?', version_output)
    if not m:
        return None
    first = int(m.group(1))
    second = int(m.group(2)) if m.group(2) else 0
    if first == 1:
        return second
    return first


def check_environment() -> EnvironmentStatus:
    """Inspecciona el entorno local (Python, Git, Java, Gradle)."""
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"

    git_ver: Optional[str] = None
    git_ok = shutil.which("git") is not None
    if git_ok:
        proc = subprocess.run(["git", "--version"], capture_output=True, text=True)
        if proc.returncode == 0:
            git_ver = proc.stdout.strip()

    java_ok = shutil.which("java") is not None
    java_raw: Optional[str] = None
    java_major: Optional[int] = None
    if java_ok:
        proc = subprocess.run(["java", "-version"], capture_output=True, text=True)
        combined = (proc.stderr or "") + "\n" + (proc.stdout or "")
        first_line = next((ln.strip() for ln in combined.splitlines() if ln.strip()), "")
        java_raw = first_line
        java_major = parse_java_major(combined)

    gradle_ok = shutil.which("gradle") is not None

    return EnvironmentStatus(
        python_version=py_ver,
        git_available=git_ok,
        git_version=git_ver,
        java_available=java_ok,
        java_raw_version=java_raw,
        java_major=java_major,
        gradle_available=gradle_ok,
    )
