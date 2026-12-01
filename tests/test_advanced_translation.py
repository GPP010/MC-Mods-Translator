from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mc_migrator.config import load_profile
from mc_migrator.phase2_ast import (
    build_project_index,
    bundle_to_ast_rules,
    load_rulesets,
    load_tiny_mappings_file,
    parse_tiny_v2_text,
    transform_java_source,
)
from mc_migrator.pipeline import run_migration_pipeline


FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "sample-fabric-mod"


def _load_26_3_rules():
    profile = load_profile(target_version="26.3")
    paths = profile.resolve_rule_paths("yarn")
    rulesets = load_rulesets(paths)
    return [r for rs in rulesets if (rs.min_target is None or rs.min_target == "26.1" or rs.min_target == "1.20.2") for r in rs.rules]


class TestAdvancedDeterministicTranslation(unittest.TestCase):
    def test_fabric_callback_lambda_inference_and_deep_chains(self) -> None:
        rules = _load_26_3_rules()
        src = (
            "package com.example;\n\n"
            "import net.fabricmc.fabric.api.event.player.UseBlockCallback;\n"
            "import net.minecraft.block.Blocks;\n"
            "import net.minecraft.util.ActionResult;\n"
            "import net.minecraft.util.math.BlockPos;\n\n"
            "public class Events {\n"
            "    public static void init() {\n"
            "        UseBlockCallback.EVENT.register((player, world, hand, hitResult) -> {\n"
            "            if (!world.isClient) {\n"
            "                BlockPos target = player.getBlockPos().up();\n"
            "                if (player.getWorld().getBlockState(target.down()).isOf(Blocks.STONE)) {\n"
            "                    player.getStackInHand(hand).decrement(1);\n"
            "                }\n"
            "            }\n"
            "            return ActionResult.PASS;\n"
            "        });\n"
            "    }\n"
            "}\n"
        )
        out, _hits, _reviews = transform_java_source(src, "Events.java", rules)
        self.assertIn("if (!world.isClientSide())", out)
        self.assertIn("BlockPos target = player.blockPosition().above();", out)
        self.assertIn("if (player.level().getBlockState(target.below()).is(Blocks.STONE))", out)
        self.assertIn("player.getItemInHand(hand).shrink(1);", out)
        self.assertIn("return InteractionResult.PASS;", out)

    def test_builtin_mc_subclass_inheritance_server_player(self) -> None:
        rules = _load_26_3_rules()
        src = (
            "package com.example;\n\n"
            "import net.minecraft.server.network.ServerPlayerEntity;\n"
            "import net.minecraft.text.Text;\n"
            "import net.minecraft.util.Formatting;\n\n"
            "public class PlayerHelper {\n"
            "    public static void reward(ServerPlayerEntity sp) {\n"
            "        sp.getMainHandStack().decrement(1);\n"
            "        if (sp.isSneaking()) {\n"
            "            sp.getWorld().breakBlock(sp.getBlockPos().down(), true);\n"
            "        }\n"
            '        var msg = Text.literal("Ok").formatted(Formatting.GREEN);\n'
            "    }\n"
            "}\n"
        )
        out, _hits, _reviews = transform_java_source(src, "PlayerHelper.java", rules)
        self.assertIn("public static void reward(ServerPlayer sp)", out)
        self.assertIn("sp.getMainHandItem().shrink(1);", out)
        self.assertIn("if (sp.isShiftKeyDown())", out)
        self.assertIn("sp.level().destroyBlock(sp.blockPosition().below(), true);", out)
        self.assertIn('var msg = Component.literal("Ok").withStyle(ChatFormatting.GREEN);', out)

    def test_project_index_transitive_override_across_files(self) -> None:
        rules = _load_26_3_rules()
        type_aliases = {r.match["old_fqn"]: r.action["new_fqn"] for r in rules if r.type == "rename_type"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_file = root / "BaseModItem.java"
            sub_file = root / "SuperWand.java"
            base_file.write_text(
                "package com.example;\n"
                "import net.minecraft.item.Item;\n"
                "public class BaseModItem extends Item {\n"
                "    public BaseModItem(Item.Settings s) { super(s); }\n"
                "}\n",
                encoding="utf-8",
            )
            sub_src = (
                "package com.example;\n"
                "import net.minecraft.item.ItemUsageContext;\n"
                "import net.minecraft.util.ActionResult;\n"
                "public class SuperWand extends BaseModItem {\n"
                "    public SuperWand(Settings s) { super(s); }\n"
                "    @Override\n"
                "    public ActionResult useOnBlock(ItemUsageContext ctx) {\n"
                "        return super.useOnBlock(ctx);\n"
                "    }\n"
                "}\n"
            )
            sub_file.write_text(sub_src, encoding="utf-8")

            index = build_project_index([base_file, sub_file], type_aliases=type_aliases)
            out, _hits, _reviews = transform_java_source(
                sub_src, "SuperWand.java", rules, project_index=index
            )
            self.assertIn("public InteractionResult useOn(UseOnContext ctx)", out)
            self.assertIn("return super.useOn(ctx);", out)

    def test_mixin_jvm_descriptor_and_method_translation(self) -> None:
        rules = _load_26_3_rules()
        src = (
            "package com.example.mixin;\n\n"
            "import net.minecraft.client.render.GameRenderer;\n"
            "import org.spongepowered.asm.mixin.Mixin;\n"
            "import org.spongepowered.asm.mixin.injection.At;\n"
            "import org.spongepowered.asm.mixin.injection.Inject;\n"
            "import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;\n\n"
            "@Mixin(GameRenderer.class)\n"
            "public class GameRendererMixin {\n"
            "    @Inject(\n"
            '        method = "renderWorld",\n'
            '        at = @At(value = "INVOKE", target = "Lnet/minecraft/item/ItemStack;decrement(I)V")\n'
            "    )\n"
            "    private void onRender(CallbackInfo ci) {}\n"
            "}\n"
        )
        out, hits, _reviews = transform_java_source(
            src, "GameRendererMixin.java", rules, translate_mixins=True
        )
        self.assertIn("import net.minecraft.client.renderer.GameRenderer;", out)
        self.assertIn('target = "Lnet/minecraft/world/item/ItemStack;shrink(I)V"', out)
        self.assertTrue(any(h.rule_type == "mixin_descriptor" for h in hits))

    def test_tiny_v2_importer_from_text_and_jar(self) -> None:
        tiny_text = (
            "tiny\t2\t0\tyarn\tmojang\n"
            "c\tnet/minecraft/custom/OldCustomHelper\tnet/minecraft/custom/NewCustomHelper\n"
            "\tm\t(I)V\toldHelperMethod\tnewHelperMethod\n"
            "\tf\tI\tOLD_CONST\tNEW_CONST\n"
        )
        bundle = parse_tiny_v2_text(tiny_text, src_ns="yarn", dst_ns="mojang")
        self.assertEqual(
            bundle.classes["net.minecraft.custom.OldCustomHelper"],
            "net.minecraft.custom.NewCustomHelper",
        )
        self.assertEqual(
            bundle.methods[("net.minecraft.custom.NewCustomHelper", "oldHelperMethod", 1)],
            "newHelperMethod",
        )
        self.assertEqual(
            bundle.fields[("net.minecraft.custom.NewCustomHelper", "OLD_CONST")],
            "NEW_CONST",
        )

        # También probar carga desde .jar
        with tempfile.TemporaryDirectory() as tmp:
            jar_path = Path(tmp) / "custom-mappings.jar"
            with zipfile.ZipFile(jar_path, "w") as zf:
                zf.writestr("mappings/mappings.tiny", tiny_text)
            loaded = load_tiny_mappings_file(jar_path)
            ast_rules = bundle_to_ast_rules(loaded)
            src = (
                "package com.example;\n"
                "import net.minecraft.custom.OldCustomHelper;\n"
                "public class UseTiny {\n"
                "    void f(OldCustomHelper h) {\n"
                "        h.oldHelperMethod(OldCustomHelper.OLD_CONST);\n"
                "    }\n"
                "}\n"
            )
            out, _hits, _reviews = transform_java_source(src, "UseTiny.java", ast_rules)
            self.assertIn("import net.minecraft.custom.NewCustomHelper;", out)
            self.assertIn("void f(NewCustomHelper h)", out)
            self.assertIn("h.newHelperMethod(NewCustomHelper.NEW_CONST);", out)

    def test_1212_recipe_ingredients_and_1214_client_item_defs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # 1.21.1: NO simplifica ingredientes ni genera assets/*/items/*.json
            out_1211 = Path(tmp) / "mod-1211"
            run_migration_pipeline(FIXTURE_DIR, target_version="1.21.1", mode="copy", output_dir=out_1211)
            rec_1211 = json.loads(
                (out_1211 / "src/main/resources/data/samplemod/recipe/ruby_block.json").read_text(encoding="utf-8")
            )
            self.assertEqual(rec_1211["key"]["R"], {"item": "samplemod:ruby"})
            self.assertFalse((out_1211 / "src/main/resources/assets/samplemod/items/ruby.json").exists())

            # 1.21.4 y 26.3: SÍ simplifica ingredientes Y genera assets/samplemod/items/ruby.json
            out_263 = Path(tmp) / "mod-263"
            run_migration_pipeline(FIXTURE_DIR, target_version="26.3", mode="copy", output_dir=out_263)
            rec_263 = json.loads(
                (out_263 / "src/main/resources/data/samplemod/recipe/ruby_block.json").read_text(encoding="utf-8")
            )
            self.assertEqual(rec_263["key"]["R"], "samplemod:ruby")
            self.assertEqual(rec_263["result"]["id"], "samplemod:ruby_block")

            item_def = out_263 / "src/main/resources/assets/samplemod/items/ruby.json"
            self.assertTrue(item_def.exists())
            parsed_def = json.loads(item_def.read_text(encoding="utf-8"))
            self.assertEqual(parsed_def["model"]["type"], "minecraft:model")
            self.assertEqual(parsed_def["model"]["model"], "samplemod:item/ruby")

            # Además verificar que el GameRendererMixin del fixture también tradujo su descriptor JVM
            mixin_text = (
                out_263 / "src/main/java/com/example/samplemod/mixin/GameRendererMixin.java"
            ).read_text(encoding="utf-8")
            self.assertIn("import net.minecraft.client.renderer.GameRenderer;", mixin_text)
            self.assertIn("Lnet/minecraft/client/renderer/GameRenderer;getFov(F)D", mixin_text)


if __name__ == "__main__":
    unittest.main()
