from __future__ import annotations

import json
import threading
import webbrowser
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

from mc_migrator import __version__
from mc_migrator.config import REPO_ROOT, list_catalog_versions, load_profile
from mc_migrator.phase1_build import detect_project
from mc_migrator.phase2_ast.mapping_bridge import fetch_and_cache_mapping_bridge
from mc_migrator.phase3_verify import check_environment
from mc_migrator.pipeline import resolve_target_loader, run_batch_migration, run_migration_pipeline
from mc_migrator.platform_utils import get_os_label, get_windows_drives, is_windows
from mc_migrator.reporting import render_markdown_report


STATIC_HTML_PATH = Path(__file__).resolve().parent / "static" / "index.html"
SAMPLE_MOD_PATH = REPO_ROOT / "tests" / "fixtures" / "sample-fabric-mod"


def _serialize_report(report, written_report: Optional[Path]) -> Dict[str, Any]:
    return {
        "source_dir": str(report.source_dir),
        "working_dir": str(report.working_dir),
        "isolation_mode": report.isolation_mode,
        "git_branch": report.git_branch,
        "dry_run": report.dry_run,
        "profile_id": report.profile_id,
        "target_mc": report.target_mc,
        "detected_loader": report.detected_loader,
        "target_loader": report.target_loader,
        "detected_mappings": report.detected_mappings,
        "mod_id": report.mod_id,
        "mod_name": report.mod_name,
        "total_ast_hits": sum(len(c.rules_applied) for c in report.phase2_changes),
        "coverage_percent": report.coverage_percent,
        "total_mc_imports": report.total_mc_imports,
        "unmapped_imports": report.unmapped_imports,
        "phase1_changes": [asdict(c) for c in report.phase1_changes],
        "phase2_changes": [asdict(c) for c in report.phase2_changes],
        "phase3_autofix_changes": [asdict(c) for c in report.phase3_autofix_changes],
        "resource_changes": [asdict(c) for c in report.resource_changes],
        "manual_reviews": [asdict(r) for r in report.manual_reviews],
        "build_check": asdict(report.build_check),
        "report_path": str(written_report) if written_report else None,
        "report_markdown": render_markdown_report(report),
    }


def _list_local_directories(requested: Optional[str]) -> Dict[str, Any]:
    home = Path.home().resolve()
    base = Path(requested).expanduser().resolve() if requested else home
    if not base.exists() or not base.is_dir():
        base = home

    entries: List[Dict[str, Any]] = []
    try:
        for child in sorted(base.iterdir(), key=lambda p: p.name.lower()):
            if child.name.startswith("."):
                continue
            if child.is_dir():
                res = child / "src" / "main" / "resources"
                is_fabric = (res / "fabric.mod.json").exists()
                is_neoforge = (res / "META-INF" / "neoforge.mods.toml").exists()
                is_forge = (res / "META-INF" / "mods.toml").exists()
                mod_loader = "fabric" if is_fabric else ("neoforge" if is_neoforge else ("forge" if is_forge else ""))
                entries.append(
                    {
                        "name": child.name,
                        "path": str(child),
                        "is_fabric_mod": is_fabric,
                        "mod_loader": mod_loader,
                    }
                )
    except PermissionError:
        pass

    bookmarks: List[Dict[str, str]] = [{"label": "Home", "path": str(home)}]
    for candidate_name in ("Desktop", "Documents", "Downloads"):
        cpath = home / candidate_name
        if cpath.is_dir():
            bookmarks.append({"label": candidate_name, "path": str(cpath)})
    if is_windows():
        for drv in get_windows_drives():
            bookmarks.append({"label": str(drv), "path": str(drv)})
    if SAMPLE_MOD_PATH.is_dir():
        bookmarks.append({"label": "Mod ejemplo", "path": str(SAMPLE_MOD_PATH)})

    parent = str(base.parent) if base.parent != base else ""
    return {
        "current_path": str(base),
        "parent_path": parent,
        "bookmarks": bookmarks,
        "entries": entries[:300],
    }


def create_ui_server(host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    """Crea el servidor HTTP local (127.0.0.1) buscando un puerto libre si `port` está ocupado."""
    html_bytes = STATIC_HTML_PATH.read_bytes()

    class MigratorUIHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, payload: Dict[str, Any], status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json_body(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}

        def do_GET(self) -> None:  # noqa: N802
            if self.path in ("/", "/index.html"):
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(html_bytes)
                return

            if self.path == "/api/health":
                self._send_json({"ok": True, "version": __version__, "os": get_os_label()})
                return

            if self.path == "/api/versions":
                env = check_environment()
                entries = [asdict(e) for e in list_catalog_versions()]
                self._send_json(
                    {
                        "default_version": "26.3",
                        "os_label": get_os_label(),
                        "versions": entries,
                        "environment": asdict(env),
                        "sample_mod_path": str(SAMPLE_MOD_PATH) if SAMPLE_MOD_PATH.is_dir() else "",
                    }
                )
                return

            self._send_json({"error": "Ruta no encontrada"}, status=HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802
            try:
                body = self._read_json_body()
            except Exception as exc:
                self._send_json({"error": f"JSON inválido: {exc}"}, status=HTTPStatus.BAD_REQUEST)
                return

            if self.path == "/api/fs/list":
                try:
                    self._send_json(_list_local_directories(body.get("path")))
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if self.path == "/api/inspect":
                try:
                    mod_dir = Path(str(body.get("mod_dir", ""))).expanduser().resolve()
                    if not mod_dir.exists() or not mod_dir.is_dir():
                        raise FileNotFoundError(f"Carpeta no encontrada: {mod_dir}")
                    target_ver = str(body.get("target_version") or "26.3")
                    req_loader = str(body.get("target_loader") or "auto")
                    info = detect_project(mod_dir)
                    eff_loader = resolve_target_loader(info.loader, req_loader)
                    target = load_profile(target_version=target_ver, target_loader=eff_loader)
                    current_mc = info.current_properties.get(
                        "minecraft_version", info.current_depends.get("minecraft", "?")
                    )
                    self._send_json(
                        {
                            "mod_id": info.mod_id,
                            "mod_name": info.mod_name or mod_dir.name,
                            "loader": info.loader,
                            "detected_mappings": info.detected_mappings,
                            "current_mc": current_mc,
                            "java_count": len(info.java_files),
                            "mixin_count": len(info.mixin_json_files),
                            "shader_count": len(info.shader_files),
                            "has_version_catalog": info.libs_versions_toml is not None,
                            "target": {
                                "loader": target.loader,
                                "minecraft_version": target.minecraft_version,
                                "java_version": target.java_version,
                                "gradle_version": target.gradle_version,
                                "loom_version": target.loom_version,
                                "loader_version": target.loader_version,
                                "fabric_api_version": target.fabric_api_version,
                                "neoforge_version": target.neoforge_version,
                                "yarn_mappings": target.yarn_mappings,
                                "unobfuscated": target.unobfuscated,
                                "synthesized": target.synthesized,
                            },
                        }
                    )
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if self.path == "/api/migrate":
                try:
                    mod_dir = Path(str(body.get("mod_dir", ""))).expanduser().resolve()
                    target_ver = str(body.get("target_version") or "26.3")
                    target_loader = str(body.get("target_loader") or "auto")
                    mode = str(body.get("mode") or "copy")
                    mappings = str(body.get("mappings") or "auto")
                    dry_run = bool(body.get("dry_run", True))
                    run_build = bool(body.get("run_build", False))
                    java_home_raw = body.get("java_home")
                    java_home = Path(str(java_home_raw)).expanduser().resolve() if java_home_raw else None
                    mappings_file_raw = body.get("mappings_file")
                    mappings_file = (
                        Path(str(mappings_file_raw)).expanduser().resolve() if mappings_file_raw else None
                    )

                    report, written = run_migration_pipeline(
                        source_dir=mod_dir,
                        target_version=target_ver,
                        target_loader=target_loader,
                        mode=mode,
                        dry_run=dry_run,
                        mappings_mode=mappings,
                        mappings_file=mappings_file,
                        run_build=run_build,
                        java_home=java_home,
                    )
                    self._send_json(_serialize_report(report, written))
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if self.path == "/api/batch":
                try:
                    parent_dir = Path(str(body.get("parent_dir", ""))).expanduser().resolve()
                    target_ver = str(body.get("target_version") or "26.3")
                    dry_run = bool(body.get("dry_run", True))
                    outcomes = run_batch_migration(
                        parent_dir=parent_dir,
                        target_version=target_ver,
                        dry_run=dry_run,
                    )
                    self._send_json(
                        {
                            "target_mc": target_ver,
                            "dry_run": dry_run,
                            "count": len(outcomes),
                            "results": [
                                {
                                    "mod_name": oc.mod_name,
                                    "mod_dir": str(oc.mod_dir),
                                    "ok": oc.ok,
                                    "error": oc.error,
                                    "phase1_count": len(oc.report.phase1_changes) if oc.report else 0,
                                    "ast_hits": sum(len(c.rules_applied) for c in oc.report.phase2_changes) if oc.report else 0,
                                    "coverage_percent": oc.report.coverage_percent if oc.report else 0.0,
                                    "manual_reviews": len(oc.report.manual_reviews) if oc.report else 0,
                                    "report_path": str(oc.report_path) if oc.report_path else None,
                                }
                                for oc in outcomes
                            ],
                        }
                    )
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if self.path == "/api/mappings/fetch":
                try:
                    from_mc = str(body.get("from_mc") or "").strip()
                    to_mc = str(body.get("to_mc") or "26.3").strip()
                    if not from_mc:
                        raise ValueError("Especifica `from_mc` (ej. `1.21.1`).")
                    target = load_profile(target_version=to_mc)
                    bridge_mode = "yarn-to-mojang" if target.unobfuscated else "yarn-to-yarn"
                    out_path, bundle = fetch_and_cache_mapping_bridge(from_mc=from_mc, to_mc=to_mc, mode=bridge_mode)
                    self._send_json(
                        {
                            "path": str(out_path),
                            "mode": bridge_mode,
                            "classes": len(bundle.classes),
                            "methods": len(bundle.methods),
                            "fields": len(bundle.fields),
                        }
                    )
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if self.path == "/api/shutdown":
                self._send_json({"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return

            self._send_json({"error": "Ruta no encontrada"}, status=HTTPStatus.NOT_FOUND)

    class ReusableThreadingHTTPServer(ThreadingHTTPServer):
        allow_reuse_address = True
        daemon_threads = True

    if port == 0:
        return ReusableThreadingHTTPServer((host, 0), MigratorUIHandler)

    last_err: Optional[OSError] = None
    for candidate_port in range(port, port + 20):
        try:
            return ReusableThreadingHTTPServer((host, candidate_port), MigratorUIHandler)
        except OSError as exc:
            last_err = exc
    raise RuntimeError(f"No se pudo abrir un puerto local a partir de {port}: {last_err}")


def start_ui_server(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    """Inicia la interfaz web local y abre el navegador del sistema."""
    server = create_ui_server(host=host, port=port)
    actual_host, actual_port = server.server_address[:2]
    url = f"http://{actual_host}:{actual_port}"

    print(f"MC-Mods-Transformer UI local ({get_os_label()}) activa en: {url}")
    print("Todo se ejecuta 100% en tu equipo. Pulsa Ctrl+C o el botón 'Salir' para cerrar.")

    if open_browser:
        threading.Timer(0.35, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor detenido.")
    finally:
        server.server_close()
