from __future__ import annotations

import os
import stat
import subprocess
import time
from pathlib import Path
from typing import Optional

from mc_migrator.config import TargetProfile
from mc_migrator.phase3_verify.env_check import check_environment
from mc_migrator.phase3_verify.error_parser import parse_build_output
from mc_migrator.platform_utils import gradlew_script_name, is_windows
from mc_migrator.reporting.models import BuildCheckResult


def run_gradle_build(
    project_dir: Path,
    profile: TargetProfile,
    timeout_seconds: int = 300,
    java_home: Optional[Path] = None,
) -> BuildCheckResult:
    """Ejecuta `./gradlew build` (o `gradlew.bat` en Windows) y devuelve un diagnóstico estructurado."""
    gradlew = project_dir / gradlew_script_name()
    if not gradlew.exists():
        return BuildCheckResult(
            attempted=False,
            skipped_reason=f"No se encontró `{gradlew_script_name()}` en la raíz del proyecto.",
        )

    # Comprobar versión de Java antes de invocar Gradle si no se especificó JAVA_HOME manual
    if java_home is None:
        env_status = check_environment()
        if not env_status.java_available:
            return BuildCheckResult(
                attempted=False,
                skipped_reason=f"No se encontró Java en PATH (MC {profile.minecraft_version} requiere Java {profile.java_version}).",
            )
        if env_status.java_major is not None and env_status.java_major < profile.java_version:
            return BuildCheckResult(
                attempted=False,
                skipped_reason=(
                    f"Java local es {env_status.java_major} ({env_status.java_raw_version}), "
                    f"pero MC {profile.minecraft_version} requiere Java {profile.java_version}. "
                    f"Instala JDK {profile.java_version} o pasa `--java-home /ruta/al/jdk-{profile.java_version}`."
                ),
            )

    if not is_windows():
        try:
            mode = gradlew.stat().st_mode
            if not (mode & stat.S_IXUSR):
                gradlew.chmod(mode | stat.S_IXUSR)
        except OSError:
            pass

    cmd = (
        ["cmd", "/c", str(gradlew), "build", "--no-daemon", "--console=plain"]
        if is_windows()
        else [str(gradlew), "build", "--no-daemon", "--console=plain"]
    )
    env = os.environ.copy()
    if java_home is not None:
        env["JAVA_HOME"] = str(java_home.resolve())
        env["PATH"] = f"{java_home.resolve() / 'bin'}{os.pathsep}{env.get('PATH', '')}"

    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(project_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
        )
    except subprocess.TimeoutExpired as exc:
        elapsed = time.monotonic() - t0
        combined = ((exc.stdout or "") if isinstance(exc.stdout, str) else "") + "\n" + (
            (exc.stderr or "") if isinstance(exc.stderr, str) else ""
        )
        return BuildCheckResult(
            attempted=True,
            succeeded=False,
            return_code=-1,
            command=" ".join(cmd),
            duration_seconds=elapsed,
            errors=parse_build_output(combined, project_dir),
            raw_log_excerpt=f"Timeout tras {timeout_seconds}s.\n" + "\n".join(combined.splitlines()[-40:]),
        )

    elapsed = time.monotonic() - t0
    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    parsed_errors = parse_build_output(combined, project_dir)
    excerpt = "\n".join(combined.splitlines()[-50:])

    return BuildCheckResult(
        attempted=True,
        succeeded=(proc.returncode == 0),
        return_code=proc.returncode,
        command=" ".join(cmd),
        duration_seconds=elapsed,
        errors=parsed_errors,
        raw_log_excerpt=excerpt,
    )
