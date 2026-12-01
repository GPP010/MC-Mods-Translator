from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mc_migrator.config import load_profile
from mc_migrator.phase1_build.gradle_version_catalog import update_libs_versions_toml
from mc_migrator.phase2_ast import (
    build_project_index,
    bundle_to_ast_rules,
    load_rulesets,
    load_tiny_mappings_file,
    parse_tiny_v2_text,
    transform_java_source,
)
from mc_migrator.phase2_ast.coverage_audit import audit_translation_coverage
from mc_migrator.phase2_ast.mapping_bridge import (
    compose_yarn_to_mojang,
    compose_yarn_to_yarn,
    parse_proguard_text,
)
from mc_migrator.phase2_ast.tiny_mappings import parse_tiny_v1_text, write_bundle_as_tiny_v2
from mc_migrator.phase3_verify import apply_deterministic_javac_fixes, parse_build_output
from mc_migrator.pipeline import run_batch_migration, run_migration_pipeline
from mc_migrator.platform_utils import to_posix_rel


FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "sample-fabric-mod"


def _load_rules_for(target_ver: str, mappings: str = "yarn"):
    from mc_migrator.versioning import version_in_range

    profile = load_profile(target_version=target_ver)
    paths = profile.resolve_rule_paths(mappings)
    rulesets = load_rulesets(paths)
    tv = profile.mc_version_obj
    out = []
    for rs in rulesets:
        if not version_in_range(tv, rs.min_target, rs.max_target):
            continue
        if rs.mappings_filter == "yarn" and mappings != "yarn":
            continue
        if rs.mappings_filter == "mojang" and mappings != "mojang":
            continue
        for r in rs.rules:
            if version_in_range(tv, r.min_target, r.max_target):
                out.append(r)
    return out


class TestMappingBridge(unittest.TestCase):
    def test_yarn_intermediary_proguard_bridge_and_roundtrip(self) -> None:
        inter_v1 = (
            "v1\tofficial\tintermediary\n"
            "CLASS\tabc\tnet/minecraft/class_100\n"
            "METHOD\tabc\t(I)V\ta\tmethod_200\n"
            "FIELD\tabc\tI\tb\tfield_300\n"
        )
        yarn_v2 = (
            "tiny\t2\t0\tintermediary\tnamed\n"
            "c\tnet/minecraft/class_100\tnet/minecraft/yarn/OldThing\n"
            "\tm\t(I)V\tmethod_200\tyarnDoThing\n"
            "\tf\tI\tfield_300\tYARN_VAL\n"
        )
        proguard_txt = (
            "# Mojang official mappings\n"
            "net.minecraft.mojang.NewThing -> abc:\n"
            "    int MOJANG_VAL -> b\n"
            "    10:20:void mojangDoThing(int) -> a\n"
        )

        inter_bundle = parse_tiny_v1_text(inter_v1)
        yarn_bundle = parse_tiny_v2_text(yarn_v2, src_ns="intermediary", dst_ns="named")
        pg = parse_proguard_text(proguard_txt)

        composed = compose_yarn_to_mojang(yarn_bundle, inter_bundle, pg)
        self.assertEqual(composed.classes["net.minecraft.yarn.OldThing"], "net.minecraft.mojang.NewThing")
        self.assertEqual(
            composed.methods[("net.minecraft.mojang.NewThing", "yarnDoThing", 1)],
            "mojangDoThing",
        )
        self.assertEqual(
            composed.fields[("net.minecraft.mojang.NewThing", "YARN_VAL")],
            "MOJANG_VAL",
        )

        with tempfile.TemporaryDirectory() as tmp:
            out_tiny = Path(tmp) / "composed.tiny"
            write_bundle_as_tiny_v2(composed, out_tiny)
            reloaded = load_tiny_mappings_file(out_tiny)
            rules = bundle_to_ast_rules(reloaded)
            src = (
                "package com.demo;\n"
                "import net.minecraft.yarn.OldThing;\n"
                "public class TestBridge {\n"
                "    void f(OldThing t) { t.yarnDoThing(OldThing.YARN_VAL); }\n"
                "}\n"
            )
            out, _, _ = transform_java_source(src, "TestBridge.java", rules)
            self.assertIn("import net.minecraft.mojang.NewThing;", out)
            self.assertIn("void f(NewThing t) { t.mojangDoThing(NewThing.MOJANG_VAL); }", out)

    def test_yarn_to_yarn_bridge(self) -> None:
        y1 = parse_tiny_v2_text(
            "tiny\t2\t0\tintermediary\tnamed\n"
            "c\tnet/minecraft/class_1\tnet/minecraft/old/Foo\n"
            "\tm\t()V\tmethod_1\toldCall\n",
            src_ns="intermediary",
            dst_ns="named",
        )
        y2 = parse_tiny_v2_text(
            "tiny\t2\t0\tintermediary\tnamed\n"
            "c\tnet/minecraft/class_1\tnet/minecraft/newer/Bar\n"
            "\tm\t()V\tmethod_1\tnewCall\n",
            src_ns="intermediary",
            dst_ns="named",
        )
        composed = compose_yarn_to_yarn(y1, y2)
        self.assertEqual(composed.classes["net.minecraft.old.Foo"], "net.minecraft.newer.Bar")
        self.assertEqual(composed.methods[("net.minecraft.newer.Bar", "oldCall", 0)], "newCall")


class TestVersionCatalogToml(unittest.TestCase):
    def test_libs_versions_toml_updates_both_1214_and_263(self) -> None:
        sample_toml = (
            "[versions]\n"
            'minecraft = "1.21.1"\n'
            'yarn = "1.21.1+build.3"\n'
            'fabric-loader = "0.16.5"\n'
            'fabric-api = "0.104.0+1.21.1"\n'
            'fabric-loom = "1.7-SNAPSHOT"\n'
            "\n"
            "[libraries]\n"
            'minecraft = { module = "com.mojang:minecraft", version.ref = "minecraft" }\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            toml_path = root / "gradle" / "libs.versions.toml"
            toml_path.parent.mkdir(parents=True)

            # 1.21.4 mantiene yarn actualizado
            toml_path.write_text(sample_toml, encoding="utf-8")
            ch_1214 = update_libs_versions_toml(toml_path, root, load_profile(target_version="1.21.4"))
            self.assertIsNotNone(ch_1214)
            txt_1214 = toml_path.read_text(encoding="utf-8")
            self.assertIn('minecraft = "1.21.4"', txt_1214)
            self.assertIn('yarn = "1.21.4+build.8"', txt_1214)
            self.assertIn('fabric-api = "0.119.2+1.21.4"', txt_1214)

            # 26.3 comenta yarn
            toml_path.write_text(sample_toml, encoding="utf-8")
            ch_263 = update_libs_versions_toml(toml_path, root, load_profile(target_version="26.3"))
            self.assertIsNotNone(ch_263)
            txt_263 = toml_path.read_text(encoding="utf-8")
            self.assertIn('minecraft = "26.3"', txt_263)
            self.assertIn("# [mc-migrate]", txt_263)
            self.assertIn('fabric-loom = "1.17"', txt_263)


class TestScopedGenericsAndStructuralRewrites(unittest.TestCase):
    def test_lexical_scopes_and_generics_and_cross_file_return_type(self) -> None:
        rules = _load_rules_for("26.3", "yarn")
        type_aliases = {r.match["old_fqn"]: r.action["new_fqn"] for r in rules if r.type == "rename_type"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            util_file = root / "ModUtils.java"
            util_file.write_text(
                "package com.example;\n"
                "import net.minecraft.item.ItemStack;\n"
                "public class ModUtils {\n"
                "    public static ItemStack findStack() { return ItemStack.EMPTY; }\n"
                "}\n",
                encoding="utf-8",
            )
            main_src = (
                "package com.example;\n"
                "import java.util.List;\n"
                "import java.util.Optional;\n"
                "import net.minecraft.item.ItemStack;\n"
                "import net.minecraft.util.math.BlockPos;\n"
                "public class ScopeDemo {\n"
                "    void m1(List<ItemStack> items, Optional<ItemStack> opt) {\n"
                "        ItemStack x = items.get(0);\n"
                "        x.decrement(1);\n"
                "        items.get(0).decrement(2);\n"
                "        opt.get().increment(3);\n"
                "        for (var s : items) {\n"
                "            s.decrement(1);\n"
                "        }\n"
                "        ModUtils.findStack().decrement(4);\n"
                "    }\n"
                "    void m2(BlockPos x) {\n"
                "        BlockPos p = x.up();\n"
                "    }\n"
                "}\n"
            )
            main_file = root / "ScopeDemo.java"
            main_file.write_text(main_src, encoding="utf-8")

            index = build_project_index([util_file, main_file], type_aliases=type_aliases)
            out, _, _ = transform_java_source(main_src, "ScopeDemo.java", rules, project_index=index)
            self.assertIn("x.shrink(1);", out)
            self.assertIn("items.get(0).shrink(2);", out)
            self.assertIn("opt.get().grow(3);", out)
            self.assertIn("s.shrink(1);", out)
            self.assertIn("ModUtils.findStack().shrink(4);", out)
            self.assertIn("BlockPos p = x.above();", out)

    def test_fabric_settings_and_registry_key_injection(self) -> None:
        rules_263 = _load_rules_for("26.3", "yarn")
        src = (
            "package com.example;\n"
            "import net.fabricmc.fabric.api.item.v1.FabricItemSettings;\n"
            "import net.fabricmc.fabric.api.object.builder.v1.block.FabricBlockSettings;\n"
            "import net.minecraft.block.Block;\n"
            "import net.minecraft.item.BlockItem;\n"
            "import net.minecraft.item.Item;\n"
            "import net.minecraft.registry.Registries;\n"
            "import net.minecraft.registry.Registry;\n"
            "import net.minecraft.util.Identifier;\n"
            "public class RegInit {\n"
            "    public static void init() {\n"
            '        Identifier id = Identifier.of("demo", "gem");\n'
            "        Block b = Registry.register(Registries.BLOCK, id, new Block(FabricBlockSettings.create().requiresTool()));\n"
            "        Registry.register(Registries.ITEM, id, new BlockItem(b, new FabricItemSettings().maxCount(16)));\n"
            "    }\n"
            "}\n"
        )
        out, _, _ = transform_java_source(
            src,
            "RegInit.java",
            rules_263,
            inject_registry_keys=True,
            unobfuscated_target=True,
        )
        self.assertNotIn("FabricItemSettings", out)
        self.assertNotIn("FabricBlockSettings", out)
        self.assertIn("BlockBehaviour.Properties.of().setId(ResourceKey.create(Registries.BLOCK, id)).requiresCorrectToolForDrops()", out)
        self.assertIn("new Item.Properties().setId(ResourceKey.create(Registries.ITEM, id)).stacksTo(16)", out)
        self.assertIn("import net.minecraft.resources.ResourceKey;", out)
        self.assertIn("import net.minecraft.core.registries.Registries;", out)


class TestResourcesAutoFixAndBatch(unittest.TestCase):
    def test_smelting_recipe_loot_table_set_nbt_and_cmd_model_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod_src = Path(tmp) / "custom-mod"
            import shutil
            shutil.copytree(FIXTURE_DIR, mod_src)

            # Añadir receta de horno 1.20.x (`result` string)
            (mod_src / "src/main/resources/data/samplemod/recipes/smelt_ruby.json").write_text(
                json.dumps({
                    "type": "minecraft:smelting",
                    "ingredient": {"item": "samplemod:ruby_ore"},
                    "result": "samplemod:ruby",
                    "experience": 0.7,
                    "cookingtime": 200,
                }),
                encoding="utf-8",
            )
            # Añadir loot table con `minecraft:set_nbt`
            lt_dir = mod_src / "src/main/resources/data/samplemod/loot_tables/blocks"
            lt_dir.mkdir(parents=True, exist_ok=True)
            (lt_dir / "ruby_block.json").write_text(
                json.dumps({
                    "type": "minecraft:block",
                    "pools": [{
                        "rolls": 1,
                        "entries": [{
                            "type": "minecraft:item",
                            "name": "samplemod:ruby_block",
                            "functions": [{"function": "minecraft:set_nbt", "tag": "{Custom:1b}"}],
                        }],
                    }],
                }),
                encoding="utf-8",
            )
            # Añadir modelo de ítem con overrides de custom_model_data
            (mod_src / "src/main/resources/assets/samplemod/models/item/ruby_wand.json").write_text(
                json.dumps({
                    "parent": "minecraft:item/handheld",
                    "overrides": [
                        {"predicate": {"custom_model_data": 1}, "model": "samplemod:item/ruby_wand_charged"},
                    ],
                }),
                encoding="utf-8",
            )

            out_dir = Path(tmp) / "migrated"
            report, _ = run_migration_pipeline(mod_src, target_version="26.3", mode="copy", output_dir=out_dir)

            # Receta de horno migrada
            smelt = json.loads((out_dir / "src/main/resources/data/samplemod/recipe/smelt_ruby.json").read_text(encoding="utf-8"))
            self.assertEqual(smelt["result"], {"id": "samplemod:ruby"})
            self.assertEqual(smelt["ingredient"], "samplemod:ruby_ore")

            # Loot table migrada
            lt = json.loads((out_dir / "src/main/resources/data/samplemod/loot_table/blocks/ruby_block.json").read_text(encoding="utf-8"))
            self.assertEqual(lt["pools"][0]["entries"][0]["functions"][0]["function"], "minecraft:set_custom_data")

            # Modelo range_dispatch generado para custom_model_data
            wand_def = json.loads((out_dir / "src/main/resources/assets/samplemod/items/ruby_wand.json").read_text(encoding="utf-8"))
            self.assertEqual(wand_def["model"]["type"], "minecraft:range_dispatch")
            self.assertEqual(wand_def["model"]["property"], "minecraft:custom_model_data")
            self.assertEqual(wand_def["model"]["entries"][0]["threshold"], 1)

            # Cobertura auditada (todas las clases del fixture mapeadas -> 100%)
            self.assertEqual(report.coverage_percent, 100.0)

    def test_phase3_deterministic_javac_autofixer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            jf = root / "src/main/java/com/example/Broken.java"
            jf.parent.mkdir(parents=True)
            jf.write_text(
                "package com.example;\n"
                "import net.minecraft.obsolete.GhostClass;\n"
                "import net.minecraft.world.item.Item;\n"
                "import net.minecraft.world.item.context.UseOnContext;\n"
                "import net.minecraft.world.InteractionResult;\n"
                "public class Broken extends Item {\n"
                "    public Broken(Properties p) { super(p); }\n"
                "    @Override\n"
                "    public InteractionResult useOnBlock(UseOnContext ctx) {\n"
                "        var x = DataComponents.CUSTOM_NAME;\n"
                "        return InteractionResult.PASS;\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )
            fake_log = (
                f"{jf}:2: error: package net.minecraft.obsolete does not exist\n"
                "import net.minecraft.obsolete.GhostClass;\n"
                "                             ^\n"
                f"{jf}:8: error: method does not override or implement a method from a supertype\n"
                "    @Override\n"
                "    ^\n"
                f"{jf}:10: error: cannot find symbol\n"
                "        var x = DataComponents.CUSTOM_NAME;\n"
                "                ^\n"
                "  symbol:   class DataComponents\n"
                "  location: class Broken\n"
            )
            errors = parse_build_output(fake_log, root)
            fixes = apply_deterministic_javac_fixes(root, errors)
            self.assertEqual(len(fixes), 1)
            fixed_text = jf.read_text(encoding="utf-8")
            self.assertNotIn("net.minecraft.obsolete.GhostClass", fixed_text)
            self.assertIn("import net.minecraft.core.component.DataComponents;", fixed_text)
            self.assertIn("public InteractionResult useOn(UseOnContext ctx)", fixed_text)

    def test_coverage_audit_reports_unmapped_yarn_imports(self) -> None:
        cov = audit_translation_coverage(
            {
                "A.java": (
                    "import net.minecraft.world.item.Item;\n"
                    "import net.minecraft.entity.ai.brain.MemoryModuleType;\n"
                )
            },
            unobfuscated_target=True,
        )
        self.assertEqual(cov.total_mc_imports, 2)
        self.assertEqual(cov.coverage_percent, 50.0)
        self.assertIn("net.minecraft.entity.ai.brain.MemoryModuleType", cov.unmapped_imports)

    def test_batch_migration_and_cross_platform_launchers(self) -> None:
        outcomes = run_batch_migration(REPO_ROOT / "tests" / "fixtures", target_version="26.3", dry_run=True)
        self.assertEqual(len(outcomes), 3)
        self.assertTrue(all(oc.ok for oc in outcomes))
        self.assertTrue(all(oc.report is not None for oc in outcomes))

        # Verificar existencia de lanzadores para macOS, Linux y Windows
        for launcher in ("start.sh", "start.bat", "start.ps1", "mc-migrate", "mc-migrate.cmd"):
            self.assertTrue((REPO_ROOT / launcher).exists(), f"Falta lanzador {launcher}")

        # Normalización POSIX de rutas relativas
        self.assertEqual(to_posix_rel(FIXTURE_DIR / "src" / "main" / "resources" / "fabric.mod.json", FIXTURE_DIR), "src/main/resources/fabric.mod.json")


if __name__ == "__main__":
    unittest.main()
