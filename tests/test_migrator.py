from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mc_migrator.config import list_catalog_versions, load_profile
from mc_migrator.phase1_build.gradle_build import update_gradle_build
from mc_migrator.phase2_ast import transform_java_source, validate_ruleset_file
from mc_migrator.phase2_ast.rule_schema import load_rulesets
from mc_migrator.phase3_verify import parse_build_output, parse_java_major
from mc_migrator.pipeline import run_migration_pipeline
from mc_migrator.versioning import McVersion, ensure_supported_target
from mc_migrator.wizard import clean_user_path


FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "sample-fabric-mod"


class TestVersioningAndCatalog(unittest.TestCase):
    def test_version_ordering_and_min_bound(self) -> None:
        self.assertLess(McVersion.parse("1.20.2"), McVersion.parse("1.20.4"))
        self.assertLess(McVersion.parse("1.20.6"), McVersion.parse("1.21"))
        self.assertLess(McVersion.parse("1.21"), McVersion.parse("1.21.1"))
        self.assertLess(McVersion.parse("1.21.11"), McVersion.parse("26.1"))
        self.assertLess(McVersion.parse("26.1"), McVersion.parse("26.3"))

        with self.assertRaises(ValueError):
            ensure_supported_target("1.20.1")
        with self.assertRaises(ValueError):
            ensure_supported_target("1.19.4")
        self.assertEqual(str(ensure_supported_target("1.20.2")), "1.20.2")

    def test_catalog_and_custom_version_synthesis(self) -> None:
        entries = list_catalog_versions()
        versions = [e.minecraft_version for e in entries]
        self.assertIn("1.20.2", versions)
        self.assertIn("1.21.4", versions)
        self.assertIn("26.3", versions)

        # Versión personalizada intermedia (no en catálogo exacto)
        p_1217 = load_profile(target_version="1.21.7")
        self.assertTrue(p_1217.synthesized)
        self.assertEqual(p_1217.java_version, 21)
        self.assertFalse(p_1217.unobfuscated)
        self.assertEqual(p_1217.yarn_mappings, "1.21.7+build.1")

        # Versión personalizada futura 26.x
        p_264 = load_profile(target_version="26.4")
        self.assertTrue(p_264.synthesized)
        self.assertEqual(p_264.java_version, 25)
        self.assertTrue(p_264.unobfuscated)
        self.assertIsNone(p_264.yarn_mappings)

    def test_clean_drag_and_drop_path(self) -> None:
        cleaned = clean_user_path(r"'/tmp/My\ Mod\ Folder'")
        self.assertEqual(str(cleaned).endswith("My Mod Folder"), True)


class TestRulesValidation(unittest.TestCase):
    def test_all_builtin_rulesets_are_valid(self) -> None:
        rules_root = REPO_ROOT / "rules" / "fabric"
        files = sorted(rules_root.rglob("*.yaml"))
        self.assertGreaterEqual(len(files), 9)
        for f in files:
            rs, errs = validate_ruleset_file(f)
            self.assertEqual(errs, [], f"Errores inesperados en {f}: {errs}")
            self.assertIsNotNone(rs)

    def test_invalid_ruleset_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.yaml"
            bad.write_text("schema_version: '2.0'\nid: 'Bad ID!'\nloader: forge\nrules: []\n", encoding="utf-8")
            rs, errs = validate_ruleset_file(bad)
            self.assertIsNone(rs)
            self.assertGreaterEqual(len(errs), 3)


class TestPhase1KotlinDsl(unittest.TestCase):
    def test_kotlin_dsl_build_update_26_3(self) -> None:
        profile = load_profile(target_version="26.3")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kts = root / "build.gradle.kts"
            kts.write_text(
                'plugins {\n'
                '    id("fabric-loom") version "1.8-SNAPSHOT"\n'
                '}\n'
                'dependencies {\n'
                '    mappings(loom.officialMojangMappings())\n'
                '    modImplementation("net.fabricmc:fabric-loader:0.16.5")\n'
                '}\n'
                'tasks.withType<JavaCompile> {\n'
                '    options.release.set(21)\n'
                '}\n'
                'java {\n'
                '    toolchain.languageVersion.set(JavaLanguageVersion.of(21))\n'
                '}\n',
                encoding="utf-8",
            )
            ch, reviews = update_gradle_build(kts, root, profile, dry_run=False)
            self.assertIsNotNone(ch)
            self.assertEqual(reviews, [])
            result = kts.read_text(encoding="utf-8")
            self.assertIn('id("net.fabricmc.fabric-loom") version "1.17"', result)
            self.assertIn("// [mc-migrate]", result)
            self.assertIn('implementation("net.fabricmc:fabric-loader:0.16.5")', result)
            self.assertIn("options.release.set(25)", result)
            self.assertIn("JavaLanguageVersion.of(25)", result)


class TestPhase2AstEngine(unittest.TestCase):
    def test_mojang_resourcelocation_to_identifier(self) -> None:
        rulesets = load_rulesets([REPO_ROOT / "rules/fabric/26.3/02-identifier-and-registry-26.3.yaml"])
        rules = [r for rs in rulesets for r in rs.rules]

        src = (
            "package com.example;\n\n"
            "import net.minecraft.resources.ResourceLocation;\n\n"
            "public class Demo {\n"
            "    // ResourceLocation en comentario no cambia\n"
            '    String label = "ResourceLocation en string no cambia";\n'
            '    ResourceLocation id = ResourceLocation.fromNamespaceAndPath("demo", "gem");\n'
            "}\n"
        )
        out, hits, _reviews = transform_java_source(src, "Demo.java", rules)
        self.assertIn("import net.minecraft.resources.Identifier;", out)
        self.assertIn('Identifier id = Identifier.fromNamespaceAndPath("demo", "gem");', out)
        self.assertIn("// ResourceLocation en comentario no cambia", out)
        self.assertIn('"ResourceLocation en string no cambia"', out)
        self.assertGreater(len(hits), 0)

    def test_atomic_swap_registries_and_registry_keys(self) -> None:
        rulesets = load_rulesets([REPO_ROOT / "rules/fabric/26.3/01-yarn-to-mojang-core.yaml"])
        rules = [r for rs in rulesets for r in rs.rules]

        src = (
            "package com.example;\n\n"
            "import net.minecraft.registry.Registries;\n"
            "import net.minecraft.registry.RegistryKeys;\n\n"
            "public class RegDemo {\n"
            "    Object a = Registries.ITEM;\n"
            "    Object b = RegistryKeys.ITEM;\n"
            "}\n"
        )
        out, _hits, _reviews = transform_java_source(src, "RegDemo.java", rules)
        self.assertIn("import net.minecraft.core.registries.BuiltInRegistries;", out)
        self.assertIn("import net.minecraft.core.registries.Registries;", out)
        self.assertIn("Object a = BuiltInRegistries.ITEM;", out)
        self.assertIn("Object b = Registries.ITEM;", out)


class TestPhase3ErrorParser(unittest.TestCase):
    def test_parse_javac_and_mixin_errors(self) -> None:
        sample_log = (
            "> Task :compileJava FAILED\n"
            "/tmp/mod/src/main/java/com/example/Demo.java:14: error: cannot find symbol\n"
            "        ResourceLocation id = ResourceLocation.parse(\"a:b\");\n"
            "        ^\n"
            "  symbol:   class ResourceLocation\n"
            "  location: class Demo\n"
            "org.spongepowered.asm.mixin.transformer.throwables.InvalidMixinException: "
            "@Redirect target renderWorld was not found\n"
            "> Could not resolve net.fabricmc.fabric-api:fabric-api:0.167.0+26.3.\n"
        )
        errors = parse_build_output(sample_log, Path("/tmp/mod"))
        categories = {e.category for e in errors}
        self.assertEqual(categories, {"javac", "mixin", "gradle"})
        javac_err = next(e for e in errors if e.category == "javac")
        self.assertEqual(javac_err.line, 14)
        self.assertIn("Identifier", javac_err.hint)

    def test_parse_java_major(self) -> None:
        self.assertEqual(parse_java_major('openjdk version "1.8.0_452"'), 8)
        self.assertEqual(parse_java_major('openjdk version "21.0.4" 2024-07-16'), 21)
        self.assertEqual(parse_java_major('openjdk version "25.0.1" 2025-10-21'), 25)


class TestMultiVersionEndToEnd(unittest.TestCase):
    def test_migrate_to_1_20_4_keeps_yarn_and_java17(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "mod-1204"
            report, written = run_migration_pipeline(
                FIXTURE_DIR,
                target_version="1.20.4",
                mode="copy",
                output_dir=out_dir,
            )
            self.assertIsNotNone(written)
            self.assertEqual(report.target_mc, "1.20.4")

            props = (out_dir / "gradle.properties").read_text(encoding="utf-8")
            self.assertIn("minecraft_version=1.20.4", props)
            self.assertIn("yarn_mappings=1.20.4+build.3", props)
            self.assertNotIn("# [mc-migrate]", props)

            build = (out_dir / "build.gradle").read_text(encoding="utf-8")
            self.assertIn("JavaVersion.VERSION_17", build)
            self.assertIn("modImplementation", build)
            self.assertIn('mappings "net.fabricmc:yarn:', build)

            mixin_cfg = json.loads((out_dir / "src/main/resources/samplemod.mixins.json").read_text(encoding="utf-8"))
            self.assertEqual(mixin_cfg["compatibilityLevel"], "JAVA_17")

            # En 1.20.4 NO se renombran carpetas plurales ni result.item
            self.assertTrue((out_dir / "src/main/resources/data/samplemod/recipes/ruby_block.json").exists())
            recipe = json.loads((out_dir / "src/main/resources/data/samplemod/recipes/ruby_block.json").read_text(encoding="utf-8"))
            self.assertIn("item", recipe["result"])

            # No debe avisar de APIs eliminadas en 26.3
            review_ids = {r.rule_id for r in report.manual_reviews}
            self.assertNotIn("flag-removed-fuel-registry", review_ids)

    def test_migrate_to_1_21_4_updates_yarn_identifiers_datapacks_and_recipes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "mod-1214"
            report, written = run_migration_pipeline(
                FIXTURE_DIR,
                target_version="1.21.4",
                mode="copy",
                output_dir=out_dir,
            )
            self.assertIsNotNone(written)
            self.assertEqual(report.target_mc, "1.21.4")

            props = (out_dir / "gradle.properties").read_text(encoding="utf-8")
            self.assertIn("minecraft_version=1.21.4", props)
            self.assertIn("yarn_mappings=1.21.4+build.8", props)
            self.assertIn("fabric_version=0.119.2+1.21.4", props)

            build = (out_dir / "build.gradle").read_text(encoding="utf-8")
            self.assertIn("id 'fabric-loom' version '1.9-SNAPSHOT'", build)
            self.assertIn("JavaVersion.VERSION_21", build)
            self.assertIn("modImplementation", build)

            # En 1.21.4 con Yarn: new Identifier -> Identifier.of (sin convertir a Mojang)
            sample_mod = (out_dir / "src/main/java/com/example/samplemod/SampleMod.java").read_text(encoding="utf-8")
            self.assertIn("import net.minecraft.util.Identifier;", sample_mod)
            self.assertIn('Identifier rubyId = Identifier.of(MOD_ID, "ruby");', sample_mod)

            # Data Components en Yarn (DataComponentTypes)
            wand = (out_dir / "src/main/java/com/example/samplemod/RubyWandItem.java").read_text(encoding="utf-8")
            self.assertIn("import net.minecraft.component.DataComponentTypes;", wand)
            self.assertIn("stack.contains(DataComponentTypes.CUSTOM_NAME)", wand)
            self.assertIn("stack.get(DataComponentTypes.CUSTOM_NAME)", wand)
            self.assertIn('Text.literal("Ruby Wand")', wand)

            # Datapack singular + receta actualizada result.item -> result.id
            recipe_path = out_dir / "src/main/resources/data/samplemod/recipe/ruby_block.json"
            self.assertTrue(recipe_path.exists())
            recipe = json.loads(recipe_path.read_text(encoding="utf-8"))
            self.assertEqual(recipe["result"]["id"], "samplemod:ruby_block")
            self.assertNotIn("item", recipe["result"])

            review_ids = {r.rule_id for r in report.manual_reviews}
            self.assertIn("flag-1212-block-settings-registry-key", review_ids)
            self.assertIn("flag-yarn-1205-get-nbt", review_ids)
            self.assertNotIn("flag-removed-fuel-registry", review_ids)

    def test_migrate_to_26_3_full_unobfuscated_and_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "mod-263"
            report, written = run_migration_pipeline(
                FIXTURE_DIR,
                target_version="26.3",
                mode="copy",
                output_dir=out_dir,
            )
            self.assertIsNotNone(written)
            self.assertTrue(written.exists())

            props = (out_dir / "gradle.properties").read_text(encoding="utf-8")
            self.assertIn("minecraft_version=26.3", props)
            self.assertIn("loader_version=0.19.5", props)
            self.assertIn("fabric_version=0.167.0+26.3", props)
            self.assertIn("# [mc-migrate]", props)

            build = (out_dir / "build.gradle").read_text(encoding="utf-8")
            self.assertIn("id 'net.fabricmc.fabric-loom' version '1.17'", build)
            self.assertIn("JavaVersion.VERSION_25", build)
            self.assertNotIn("modImplementation", build)

            sample_mod = (out_dir / "src/main/java/com/example/samplemod/SampleMod.java").read_text(encoding="utf-8")
            self.assertIn("import net.minecraft.resources.Identifier;", sample_mod)
            self.assertIn("new Item(new Item.Properties().stacksTo(16).fireResistant())", sample_mod)
            self.assertIn("new Block(BlockBehaviour.Properties.of().requiresCorrectToolForDrops())", sample_mod)
            self.assertIn('Identifier rubyId = Identifier.fromNamespaceAndPath(MOD_ID, "ruby");', sample_mod)
            self.assertIn('Identifier vanillaRef = Identifier.withDefaultNamespace("stone");', sample_mod)
            self.assertIn("Registry.register(BuiltInRegistries.ITEM, rubyId, RUBY);", sample_mod)
            self.assertIn("ResourceKey<Item> itemKey = ResourceKey.of(Registries.ITEM, rubyId);", sample_mod)

            wand = (out_dir / "src/main/java/com/example/samplemod/RubyWandItem.java").read_text(encoding="utf-8")
            self.assertIn("import net.minecraft.core.component.DataComponents;", wand)
            self.assertIn("public RubyWandItem(Item.Properties settings)", wand)
            # @Override useOnBlock -> useOn + super.useOn + métodos encadenados
            self.assertIn("public InteractionResult useOn(UseOnContext context)", wand)
            self.assertIn("BlockPos above = context.getClickedPos().above();", wand)
            self.assertIn("if (!context.getLevel().isClientSide())", wand)
            self.assertIn("context.getItemInHand().shrink(1);", wand)
            self.assertIn("return super.useOn(context);", wand)
            self.assertIn("ItemStack stack = player.getItemInHand(hand);", wand)
            self.assertIn("if (!stack.has(DataComponents.CUSTOM_NAME))", wand)
            self.assertIn('stack.set(DataComponents.CUSTOM_NAME, Component.literal("Ruby Wand"));', wand)

            # Datapack singular + receta JSON migrada
            recipe = json.loads(
                (out_dir / "src/main/resources/data/samplemod/recipe/ruby_block.json").read_text(encoding="utf-8")
            )
            self.assertEqual(recipe["result"]["id"], "samplemod:ruby_block")

            review_ids = {r.rule_id for r in report.manual_reviews}
            self.assertIn("flag-removed-fuel-registry", review_ids)
            self.assertIn("flag-legacy-itemstack-get-nbt", review_ids)
            self.assertIn("flag-render-mixins", review_ids)
            self.assertIn("flag-redirect-mixins", review_ids)
            self.assertIn("resource-shader-review", review_ids)

    def test_dry_run_leaves_source_untouched(self) -> None:
        before = (FIXTURE_DIR / "gradle.properties").read_text(encoding="utf-8")
        report, written = run_migration_pipeline(FIXTURE_DIR, target_version="1.21.4", dry_run=True)
        self.assertIsNone(written)
        self.assertEqual(report.target_mc, "1.21.4")
        self.assertEqual((FIXTURE_DIR / "gradle.properties").read_text(encoding="utf-8"), before)

    def test_git_branch_isolation_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "git-mod"
            shutil.copytree(FIXTURE_DIR, repo)
            subprocess.run(["git", "-C", str(repo), "init"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True)
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "initial"], check=True, capture_output=True)

            report, _ = run_migration_pipeline(repo, target_version="1.21.4", mode="git-branch", dry_run=False)
            self.assertIsNotNone(report.git_branch)
            self.assertTrue(report.git_branch.startswith("migrate/mc-1.21.4-"))


if __name__ == "__main__":
    unittest.main()
