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

from mc_migrator.pipeline import run_migration_pipeline


FABRIC_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "sample-fabric-mod"
FORGE_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "sample-forge-mod"
NEOFORGE_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "sample-neoforge-mod"


class TestCrossLoaderConversions(unittest.TestCase):
    def test_forge_to_fabric_26_3(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "forge-as-fabric"
            report, written = run_migration_pipeline(
                FORGE_FIXTURE,
                target_version="26.3",
                target_loader="fabric",
                mode="copy",
                output_dir=out_dir,
            )
            self.assertIsNotNone(written)
            self.assertEqual(report.detected_loader, "forge")
            self.assertEqual(report.target_loader, "fabric")

            # Metadatos convertidos: fabric.mod.json creado, mods.toml eliminado
            fmj_path = out_dir / "src/main/resources/fabric.mod.json"
            self.assertTrue(fmj_path.exists())
            self.assertFalse((out_dir / "src/main/resources/META-INF/mods.toml").exists())
            fmj = json.loads(fmj_path.read_text(encoding="utf-8"))
            self.assertEqual(fmj["id"], "forgedemo")
            self.assertEqual(fmj["entrypoints"]["main"], ["com.example.forgedemo.ForgeDemoMod"])
            self.assertEqual(fmj["depends"]["minecraft"], "~26.3")

            # build.gradle generado para Fabric Loom 1.17 + backup guardado
            build = (out_dir / "build.gradle").read_text(encoding="utf-8")
            self.assertIn("net.fabricmc.fabric-loom", build)
            self.assertIn("1.17", build)
            self.assertTrue((out_dir / "build.gradle.pre-loader-migration.bak").exists())

            # Código Java convertido
            java_out = (out_dir / "src/main/java/com/example/forgedemo/ForgeDemoMod.java").read_text(encoding="utf-8")
            self.assertIn("import net.fabricmc.api.ModInitializer;", java_out)
            self.assertIn("public class ForgeDemoMod implements ModInitializer", java_out)
            self.assertIn("public void onInitialize()", java_out)
            self.assertIn("Registry.register(BuiltInRegistries.ITEM, Identifier.fromNamespaceAndPath(MOD_ID, \"ruby\")", java_out)
            self.assertIn("Registry.register(BuiltInRegistries.BLOCK, Identifier.fromNamespaceAndPath(MOD_ID, \"ruby_block\")", java_out)
            self.assertIn("@Environment(EnvType.CLIENT)", java_out)
            self.assertIn("FabricLoader.getInstance().isModLoaded(\"jei\")", java_out)
            self.assertIn("FabricLoader.getInstance().getConfigDir()", java_out)
            self.assertIn("RUBY != null", java_out)
            self.assertNotIn("RUBY.get()", java_out)
            self.assertNotIn("DeferredRegister", java_out)

    def test_neoforge_to_fabric_26_3(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "neoforge-as-fabric"
            report, _ = run_migration_pipeline(
                NEOFORGE_FIXTURE,
                target_version="26.3",
                target_loader="fabric",
                mode="copy",
                output_dir=out_dir,
            )
            self.assertEqual(report.detected_loader, "neoforge")
            self.assertEqual(report.target_loader, "fabric")

            fmj = json.loads((out_dir / "src/main/resources/fabric.mod.json").read_text(encoding="utf-8"))
            self.assertEqual(fmj["id"], "neodemo")
            self.assertEqual(fmj["entrypoints"]["main"], ["com.example.neodemo.NeoDemoMod"])

            java_out = (out_dir / "src/main/java/com/example/neodemo/NeoDemoMod.java").read_text(encoding="utf-8")
            self.assertIn("public class NeoDemoMod implements ModInitializer", java_out)
            self.assertIn("public void onInitialize()", java_out)
            self.assertIn('Registry.register(BuiltInRegistries.ITEM, Identifier.fromNamespaceAndPath(MOD_ID, "sapphire")', java_out)
            self.assertIn("SAPPHIRE != null", java_out)
            self.assertIn('FabricLoader.getInstance().isModLoaded("jei")', java_out)
            # Debe advertir sobre @SubscribeEvent pendiente
            self.assertTrue(any(r.rule_id == "fl2f-flag-subscribe-event" for r in report.manual_reviews))

    def test_fabric_yarn_to_neoforge_26_3(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "fabric-as-neoforge"
            report, _ = run_migration_pipeline(
                FABRIC_FIXTURE,
                target_version="26.3",
                target_loader="neoforge",
                mode="copy",
                output_dir=out_dir,
            )
            self.assertEqual(report.detected_loader, "fabric")
            self.assertEqual(report.target_loader, "neoforge")

            # Metadatos convertidos a neoforge.mods.toml
            toml_path = out_dir / "src/main/resources/META-INF/neoforge.mods.toml"
            self.assertTrue(toml_path.exists())
            self.assertFalse((out_dir / "src/main/resources/fabric.mod.json").exists())
            toml_txt = toml_path.read_text(encoding="utf-8")
            self.assertIn('modId="samplemod"', toml_txt)
            self.assertIn('config="samplemod.mixins.json"', toml_txt)

            # build.gradle generado para ModDevGradle
            build = (out_dir / "build.gradle").read_text(encoding="utf-8")
            self.assertIn("net.neoforged.moddev", build)

            # Entrypoint convertido a @Mod + Yarn traducido a Mojang oficial
            sample_mod = (out_dir / "src/main/java/com/example/samplemod/SampleMod.java").read_text(encoding="utf-8")
            self.assertIn("@Mod(MOD_ID)", sample_mod)
            self.assertIn("public SampleMod(IEventBus modEventBus)", sample_mod)
            self.assertIn("import net.neoforged.fml.common.Mod;", sample_mod)
            self.assertIn("import net.minecraft.resources.Identifier;", sample_mod)
            self.assertNotIn("implements ModInitializer", sample_mod)

    def test_forge_to_neoforge_26_3(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "forge-as-neoforge"
            report, _ = run_migration_pipeline(
                FORGE_FIXTURE,
                target_version="26.3",
                target_loader="neoforge",
                mode="copy",
                output_dir=out_dir,
            )
            self.assertEqual(report.detected_loader, "forge")
            self.assertEqual(report.target_loader, "neoforge")

            self.assertTrue((out_dir / "src/main/resources/META-INF/neoforge.mods.toml").exists())
            self.assertFalse((out_dir / "src/main/resources/META-INF/mods.toml").exists())

            java_out = (out_dir / "src/main/java/com/example/forgedemo/ForgeDemoMod.java").read_text(encoding="utf-8")
            self.assertIn("import net.neoforged.fml.common.Mod;", java_out)
            self.assertIn("import net.neoforged.neoforge.common.NeoForge;", java_out)
            self.assertIn("import net.neoforged.neoforge.registries.DeferredHolder;", java_out)
            self.assertIn("import net.minecraft.resources.Identifier;", java_out)
            self.assertIn("public ForgeDemoMod(IEventBus modEventBus)", java_out)
            self.assertNotIn("FMLJavaModLoadingContext", java_out)
            self.assertIn("NeoForge.EVENT_BUS.register(this);", java_out)
            self.assertIn("Identifier id = Identifier.fromNamespaceAndPath(MOD_ID, \"ruby\");", java_out)

    def test_neoforge_subscribe_events_and_sound_registry_to_fabric(self) -> None:
        java_out = (REPO_ROOT / "tests/fixtures/sample-neoforge-mod/src/main/java/com/example/neodemo/NeoDemoMod.java").read_text(encoding="utf-8")
        self.assertIn("@SubscribeEvent", java_out)

        from mc_migrator.config import load_profile
        from mc_migrator.phase2_ast.loader_converter import convert_forge_like_file_to_fabric

        src = (
            "package com.example;\n"
            "import net.minecraft.core.registries.Registries;\n"
            "import net.minecraft.sounds.SoundEvent;\n"
            "import net.neoforged.bus.api.IEventBus;\n"
            "import net.neoforged.bus.api.SubscribeEvent;\n"
            "import net.neoforged.fml.common.Mod;\n"
            "import net.neoforged.neoforge.common.NeoForge;\n"
            "import net.neoforged.neoforge.event.server.ServerStartingEvent;\n"
            "import net.neoforged.neoforge.registries.DeferredHolder;\n"
            "import net.neoforged.neoforge.registries.DeferredRegister;\n"
            "@Mod(\"demo\")\n"
            "public class DemoMod {\n"
            "    public static final DeferredRegister<SoundEvent> SOUNDS = DeferredRegister.create(Registries.SOUND_EVENT, \"demo\");\n"
            "    public static final DeferredHolder<SoundEvent, SoundEvent> PING = SOUNDS.register(\"ping\", () -> SoundEvent.createVariableRangeEvent(null));\n"
            "    public DemoMod(IEventBus modEventBus) {\n"
            "        SOUNDS.register(modEventBus);\n"
            "        NeoForge.EVENT_BUS.register(this);\n"
            "    }\n"
            "    @SubscribeEvent\n"
            "    public void onServerStart(ServerStartingEvent event) {\n"
            "        var srv = event.getServer();\n"
            "    }\n"
            "}\n"
        )
        out, _ = convert_forge_like_file_to_fabric(src, load_profile(target_version="26.3"), "demo", {"PING"})
        self.assertIn("Registry.register(BuiltInRegistries.SOUND_EVENT", out)
        self.assertIn("ServerLifecycleEvents.SERVER_STARTING.register(server -> onServerStart(server));", out)
        self.assertIn("private static void onServerStart(MinecraftServer server)", out)
        self.assertIn("var srv = server;", out)
        self.assertNotIn("@SubscribeEvent", out)
        self.assertNotIn("NeoForge.EVENT_BUS.register", out)


if __name__ == "__main__":
    unittest.main()
