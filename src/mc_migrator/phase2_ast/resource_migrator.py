from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Dict, List, Tuple

from mc_migrator.config import TargetProfile
from mc_migrator.phase1_build.detector import (
    LEGACY_DATAPACK_RENAMES,
    LEGACY_TAG_SUBDIR_RENAMES,
    ModProjectInfo,
)
from mc_migrator.platform_utils import to_posix_rel, write_utf8_text
from mc_migrator.reporting.models import FileChange, ManualReviewItem, make_unified_diff
from mc_migrator.versioning import McVersion

V_1_21_2 = McVersion.parse("1.21.2")
V_1_21_4 = McVersion.parse("1.21.4")


def _merge_or_move_dir(src_dir: Path, dst_dir: Path) -> None:
    """Mueve src_dir a dst_dir fusionando si dst_dir ya existía."""
    if not dst_dir.exists():
        shutil.move(str(src_dir), str(dst_dir))
        return
    for item in src_dir.rglob("*"):
        rel = item.relative_to(src_dir)
        target = dst_dir / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                shutil.move(str(item), str(target))
    shutil.rmtree(src_dir, ignore_errors=True)


def _simplify_ingredient_1212(ing: Any) -> Tuple[Any, bool]:
    """Simplifica ingredientes de recetas para MC >= 1.21.2 (`{"item":"x"}` -> `"x"`, `{"tag":"t"}` -> `"#t"`)."""
    if isinstance(ing, dict) and len(ing) == 1:
        if "item" in ing and isinstance(ing["item"], str):
            return ing["item"], True
        if "tag" in ing and isinstance(ing["tag"], str):
            tag = ing["tag"]
            return (tag if tag.startswith("#") else f"#{tag}"), True
    if isinstance(ing, list):
        changed = False
        new_list = []
        for el in ing:
            nel, ch = _simplify_ingredient_1212(el)
            changed = changed or ch
            new_list.append(nel)
        return new_list, changed
    return ing, False


def _upgrade_recipe_json_files(
    data_root: Path,
    project_root: Path,
    upgrade_result_id: bool,
    simplify_ingredients: bool,
    dry_run: bool,
) -> List[FileChange]:
    """Migra recetas JSON: `result.item` -> `result.id`, `result` string -> objeto (horno/cortapiedras), e ingredientes 1.21.2+."""
    changes: List[FileChange] = []
    for ns_dir in sorted(data_root.iterdir()):
        if not ns_dir.is_dir():
            continue
        for folder_name in ("recipe", "recipes"):
            rec_dir = ns_dir / folder_name
            if not rec_dir.is_dir():
                continue
            for recipe_file in sorted(rec_dir.rglob("*.json")):
                original = recipe_file.read_text(encoding="utf-8", errors="replace")
                try:
                    data = json.loads(original)
                except json.JSONDecodeError:
                    continue
                if not isinstance(data, dict):
                    continue

                file_summary: List[str] = []

                # 1.20.5+: result.item -> result.id y result string (smelting/blasting/smoking/stonecutting) -> { "id": ... }
                if upgrade_result_id:
                    result = data.get("result")
                    if isinstance(result, dict) and "item" in result and "id" not in result:
                        item_val = result.pop("item")
                        new_result = {"id": item_val}
                        for k, v in result.items():
                            new_result[k] = v
                        data["result"] = new_result
                        file_summary.append(f"Receta 1.20.5+: `result.item` → `result.id` (`{item_val}`)")
                    elif isinstance(result, str):
                        new_result_obj: Dict[str, Any] = {"id": result}
                        if "count" in data and isinstance(data["count"], int):
                            new_result_obj["count"] = data.pop("count")
                        data["result"] = new_result_obj
                        file_summary.append(f"Receta horno/cortapiedras 1.20.5+: `result` string → objeto `{{id: \"{result}\"}}`")

                # 1.21.2+: ingredientes `{ "item": "..." }` -> `"..."` y `{ "tag": "..." }` -> `"#..."`
                if simplify_ingredients:
                    ing_changed = False
                    if isinstance(data.get("key"), dict):
                        for k, v in list(data["key"].items()):
                            nv, ch = _simplify_ingredient_1212(v)
                            if ch:
                                data["key"][k] = nv
                                ing_changed = True
                    if isinstance(data.get("ingredients"), list):
                        nv, ch = _simplify_ingredient_1212(data["ingredients"])
                        if ch:
                            data["ingredients"] = nv
                            ing_changed = True
                    if "ingredient" in data:
                        nv, ch = _simplify_ingredient_1212(data["ingredient"])
                        if ch:
                            data["ingredient"] = nv
                            ing_changed = True
                    if ing_changed:
                        file_summary.append("Receta 1.21.2+: ingredientes simplificados al formato string")

                if file_summary:
                    updated = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
                    rel_path = to_posix_rel(recipe_file, project_root)
                    if not dry_run:
                        write_utf8_text(recipe_file, updated)
                    changes.append(
                        FileChange(
                            phase="resources",
                            rel_path=rel_path,
                            summary=file_summary,
                            diff=make_unified_diff(original, updated, rel_path),
                            applied=not dry_run,
                        )
                    )
    return changes


def _migrate_loot_table_set_nbt(node: Any) -> int:
    """Reemplaza recursivamente `"function": "minecraft:set_nbt"` por `"minecraft:set_custom_data"`."""
    count = 0
    if isinstance(node, dict):
        fn = node.get("function")
        if fn in ("minecraft:set_nbt", "set_nbt"):
            node["function"] = "minecraft:set_custom_data"
            count += 1
        for val in node.values():
            count += _migrate_loot_table_set_nbt(val)
    elif isinstance(node, list):
        for el in node:
            count += _migrate_loot_table_set_nbt(el)
    return count


def _upgrade_loot_tables_1205(
    data_root: Path,
    project_root: Path,
    dry_run: bool,
) -> Tuple[List[FileChange], List[ManualReviewItem]]:
    """Migra `minecraft:set_nbt` -> `minecraft:set_custom_data` en loot tables (MC >= 1.20.5)."""
    changes: List[FileChange] = []
    reviews: List[ManualReviewItem] = []

    for ns_dir in sorted(data_root.iterdir()):
        if not ns_dir.is_dir():
            continue
        for folder in ("loot_table", "loot_tables"):
            lt_dir = ns_dir / folder
            if not lt_dir.is_dir():
                continue
            for lt_file in sorted(lt_dir.rglob("*.json")):
                original = lt_file.read_text(encoding="utf-8", errors="replace")
                if "set_nbt" not in original:
                    continue
                rel_path = to_posix_rel(lt_file, project_root)
                try:
                    data = json.loads(original)
                except json.JSONDecodeError:
                    reviews.append(
                        ManualReviewItem(
                            severity="warning",
                            category="loot-table-nbt",
                            rel_path=rel_path,
                            line=None,
                            rule_id="resource-loot-table-set-nbt",
                            reason="Loot table con `set_nbt` pero JSON inválido; requiere revisión manual.",
                            suggestion="Corregir JSON y migrar `minecraft:set_nbt` a `minecraft:set_custom_data`.",
                        )
                    )
                    continue

                migrated_count = _migrate_loot_table_set_nbt(data)
                if migrated_count > 0:
                    updated = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
                    if not dry_run:
                        write_utf8_text(lt_file, updated)
                    changes.append(
                        FileChange(
                            phase="resources",
                            rel_path=rel_path,
                            summary=[
                                f"Loot table 1.20.5+: `minecraft:set_nbt` → `minecraft:set_custom_data` ({migrated_count} ocurrencia(s))"
                            ],
                            diff=make_unified_diff(original, updated, rel_path),
                            applied=not dry_run,
                        )
                    )
    return changes, reviews


def _build_client_item_payload(ns: str, model_id: str, model_file: Path) -> Tuple[Dict[str, Any], str]:
    """Construye el JSON de `assets/<ns>/items/<name>.json` (soporta `overrides` con `custom_model_data`)."""
    fallback_model = {"type": "minecraft:model", "model": f"{ns}:item/{model_id}"}
    try:
        raw_model = json.loads(model_file.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return {"model": fallback_model}, f"Generada definición de ítem cliente (MC >= 1.21.4) para `{ns}:item/{model_id}`"

    overrides = raw_model.get("overrides") if isinstance(raw_model, dict) else None
    if isinstance(overrides, list) and overrides:
        cmd_entries = []
        for ov in overrides:
            if not isinstance(ov, dict):
                continue
            pred = ov.get("predicate", {})
            ov_model = ov.get("model")
            if isinstance(pred, dict) and "custom_model_data" in pred and isinstance(ov_model, str):
                cmd_entries.append(
                    {
                        "threshold": pred["custom_model_data"],
                        "model": {"type": "minecraft:model", "model": ov_model},
                    }
                )
        if cmd_entries:
            cmd_entries.sort(key=lambda e: float(e["threshold"]))
            return (
                {
                    "model": {
                        "type": "minecraft:range_dispatch",
                        "property": "minecraft:custom_model_data",
                        "fallback": fallback_model,
                        "entries": cmd_entries,
                    }
                },
                f"Generada definición `range_dispatch` (`custom_model_data`, {len(cmd_entries)} overrides) para `{ns}:item/{model_id}`",
            )

    return {"model": fallback_model}, f"Generada definición de ítem cliente (MC >= 1.21.4) para `{ns}:item/{model_id}`"


def _generate_client_item_definitions_1214(
    assets_root: Path,
    project_root: Path,
    dry_run: bool,
) -> List[FileChange]:
    """Para MC >= 1.21.4, genera `assets/<ns>/items/<name>.json` faltantes a partir de `models/item/*.json`."""
    changes: List[FileChange] = []
    if not assets_root.is_dir():
        return changes

    for ns_dir in sorted(assets_root.iterdir()):
        if not ns_dir.is_dir():
            continue
        ns = ns_dir.name
        item_models_dir = ns_dir / "models" / "item"
        if not item_models_dir.is_dir():
            continue

        client_items_dir = ns_dir / "items"
        for model_file in sorted(item_models_dir.rglob("*.json")):
            rel_model = model_file.relative_to(item_models_dir)
            model_id = rel_model.with_suffix("").as_posix()
            target_item_def = client_items_dir / rel_model
            if target_item_def.exists():
                continue

            payload, desc = _build_client_item_payload(ns, model_id, model_file)
            content = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
            rel_path = to_posix_rel(target_item_def, project_root)
            if not dry_run:
                write_utf8_text(target_item_def, content)
            changes.append(
                FileChange(
                    phase="resources",
                    rel_path=rel_path,
                    summary=[desc],
                    diff=make_unified_diff("", content, rel_path),
                    applied=not dry_run,
                )
            )
    return changes


def run_resource_migrations(
    project: ModProjectInfo,
    profile: TargetProfile,
    dry_run: bool = False,
) -> Tuple[List[FileChange], List[ManualReviewItem]]:
    """Migra datapacks, recetas JSON, loot tables, modelos de ítem cliente 1.21.4+, pack.mcmeta y shaders."""
    changes: List[FileChange] = []
    reviews: List[ManualReviewItem] = []
    target_ver = profile.mc_version_obj

    res_root = project.root / "src" / "main" / "resources"
    data_root = res_root / "data"
    assets_root = res_root / "assets"

    if data_root.exists():
        # 1. Renombrar carpetas plurales -> singulares SOLO para MC >= 1.21
        if profile.uses_singular_datapack_dirs:
            for ns_dir in sorted(data_root.iterdir()):
                if not ns_dir.is_dir():
                    continue
                for old_name, new_name in LEGACY_DATAPACK_RENAMES.items():
                    src_dir = ns_dir / old_name
                    if src_dir.is_dir():
                        dst_dir = ns_dir / new_name
                        old_rel = to_posix_rel(src_dir, project.root)
                        new_rel = to_posix_rel(dst_dir, project.root)
                        if not dry_run:
                            _merge_or_move_dir(src_dir, dst_dir)
                        changes.append(
                            FileChange(
                                phase="resources",
                                rel_path=old_rel,
                                summary=[f"Carpeta datapack renombrada (MC >= 1.21): `{old_rel}/` → `{new_rel}/`"],
                                applied=not dry_run,
                            )
                        )

                tags_dir = ns_dir / "tags"
                if tags_dir.is_dir():
                    for old_tag, new_tag in LEGACY_TAG_SUBDIR_RENAMES.items():
                        src_dir = tags_dir / old_tag
                        if src_dir.is_dir():
                            dst_dir = tags_dir / new_tag
                            old_rel = to_posix_rel(src_dir, project.root)
                            new_rel = to_posix_rel(dst_dir, project.root)
                            if not dry_run:
                                _merge_or_move_dir(src_dir, dst_dir)
                            changes.append(
                                FileChange(
                                    phase="resources",
                                    rel_path=old_rel,
                                    summary=[f"Carpeta de tags renombrada (MC >= 1.21): `{old_rel}/` → `{new_rel}/`"],
                                    applied=not dry_run,
                                )
                            )

        # 2. Recetas JSON (1.20.5+ result.id / smelting / stonecutting y 1.21.2+ ingredientes) + Loot tables
        if profile.uses_data_components:
            changes.extend(
                _upgrade_recipe_json_files(
                    data_root,
                    project.root,
                    upgrade_result_id=True,
                    simplify_ingredients=(target_ver >= V_1_21_2),
                    dry_run=dry_run,
                )
            )
            lt_changes, lt_reviews = _upgrade_loot_tables_1205(data_root, project.root, dry_run=dry_run)
            changes.extend(lt_changes)
            reviews.extend(lt_reviews)

    # 3. Auto-generar `assets/<ns>/items/<name>.json` (incluyendo custom_model_data overrides) para MC >= 1.21.4
    if target_ver >= V_1_21_4 and assets_root.exists():
        changes.extend(_generate_client_item_definitions_1214(assets_root, project.root, dry_run=dry_run))

    # 4. Actualizar pack.mcmeta si existe en resources
    pack_mcmeta = res_root / "pack.mcmeta"
    if pack_mcmeta.exists():
        rel_path = to_posix_rel(pack_mcmeta, project.root)
        original = pack_mcmeta.read_text(encoding="utf-8")
        try:
            data = json.loads(original)
            pack_obj = data.get("pack")
            target_fmt = profile.pack_formats.get("resource_pack")
            if isinstance(pack_obj, dict) and target_fmt and pack_obj.get("pack_format") != target_fmt:
                old_fmt = pack_obj.get("pack_format")
                pack_obj["pack_format"] = target_fmt
                updated = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
                if not dry_run:
                    write_utf8_text(pack_mcmeta, updated)
                changes.append(
                    FileChange(
                        phase="resources",
                        rel_path=rel_path,
                        summary=[f"`pack.pack_format`: `{old_fmt}` → `{target_fmt}` (MC {profile.minecraft_version})"],
                        diff=make_unified_diff(original, updated, rel_path),
                        applied=not dry_run,
                    )
                )
        except json.JSONDecodeError:
            reviews.append(
                ManualReviewItem(
                    severity="warning",
                    category="resources",
                    rel_path=rel_path,
                    line=None,
                    rule_id="resource-invalid-pack-mcmeta",
                    reason="pack.mcmeta contiene JSON inválido y no pudo actualizarse automáticamente.",
                    suggestion="Revisar y corregir pack.mcmeta manualmente.",
                )
            )

    # 5. Marcar shaders detectados para revisión manual
    for shader in project.shader_files:
        rel_path = to_posix_rel(shader, project.root)
        reviews.append(
            ManualReviewItem(
                severity="warning",
                category="shaders",
                rel_path=rel_path,
                line=None,
                rule_id="resource-shader-review",
                reason=(
                    f"Archivo de shader detectado; el pipeline gráfico y formatos de shaders "
                    f"suelen cambiar al migrar hacia MC {profile.minecraft_version}."
                ),
                suggestion=f"Revisar uniforms, samplers y estructura de shader contra Minecraft {profile.minecraft_version}.",
            )
        )

    return changes, reviews
