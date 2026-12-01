from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional


IGNORE_COPY_DIRS = {".gradle", "build", ".idea", "run", ".DS_Store"}


@dataclass
class WorkspaceContext:
    source_dir: Path
    working_dir: Path
    mode: str  # "copy" | "git-branch" | "dry-run"
    git_branch: Optional[str]
    dry_run: bool


def _is_git_repo(path: Path) -> bool:
    result = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
        text=True,
    )
    return result.returncode == 0 and result.stdout.strip() == "true"


def _git_has_uncommitted_changes(path: Path) -> bool:
    result = subprocess.run(
        ["git", "-C", str(path), "status", "--porcelain"],
        capture_output=True,
        text=True,
    )
    return result.returncode == 0 and bool(result.stdout.strip())


def prepare_workspace(
    source_dir: Path,
    mode: str = "copy",
    output_dir: Optional[Path] = None,
    target_mc: str = "26.3",
    dry_run: bool = False,
    overwrite: bool = False,
) -> WorkspaceContext:
    """Prepara un entorno seguro de trabajo sin modificar el código original.

    Modos:
      - copy (por defecto): crea una copia limpia del mod en `<mod>-mc26.3` o `--output`.
      - git-branch: crea una rama nueva `migrate/mc-26.3-<timestamp>` sobre un repo Git limpio.
    En `--dry-run`, no crea copias ni ramas y trabaja en modo solo lectura sobre `source_dir`.
    """
    src = source_dir.resolve()
    if not src.exists() or not src.is_dir():
        raise FileNotFoundError(f"La carpeta del mod no existe: {src}")

    if mode not in {"copy", "git-branch"}:
        raise ValueError(f"Modo de aislamiento no válido: {mode!r}. Usa 'copy' o 'git-branch'.")

    if dry_run:
        return WorkspaceContext(
            source_dir=src,
            working_dir=src,
            mode=mode,
            git_branch=None,
            dry_run=True,
        )

    if mode == "git-branch":
        if not _is_git_repo(src):
            raise RuntimeError(
                f"El directorio {src} no es un repositorio Git. "
                "Usa `--mode copy` (por defecto) o inicializa Git primero."
            )
        if _git_has_uncommitted_changes(src):
            raise RuntimeError(
                "El repositorio Git tiene cambios sin commitear. "
                "Haz commit o stash antes de usar `--mode git-branch`, o usa `--mode copy`."
            )
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        branch_name = f"migrate/mc-{target_mc}-{stamp}"
        proc = subprocess.run(
            ["git", "-C", str(src), "checkout", "-b", branch_name],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"No se pudo crear la rama Git {branch_name}: {proc.stderr.strip()}")
        return WorkspaceContext(
            source_dir=src,
            working_dir=src,
            mode="git-branch",
            git_branch=branch_name,
            dry_run=False,
        )

    # Modo 'copy'
    if output_dir is not None:
        dest = output_dir.resolve()
    else:
        dest = src.parent / f"{src.name}-mc{target_mc}"

    if dest == src:
        raise ValueError("El directorio de salida no puede ser el mismo que el directorio origen.")

    if dest.exists():
        if not overwrite:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            dest = dest.parent / f"{dest.name}-{stamp}"
        else:
            shutil.rmtree(dest)

    def _ignore(_dir: str, names: list[str]) -> set[str]:
        return {n for n in names if n in IGNORE_COPY_DIRS}

    shutil.copytree(src, dest, ignore=_ignore)
    return WorkspaceContext(
        source_dir=src,
        working_dir=dest,
        mode="copy",
        git_branch=None,
        dry_run=False,
    )
