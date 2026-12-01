package com.example.samplemod;

import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.registry.FuelRegistry;
import net.minecraft.block.AbstractBlock;
import net.minecraft.block.Block;
import net.minecraft.item.BlockItem;
import net.minecraft.item.Item;
import net.minecraft.registry.Registries;
import net.minecraft.registry.Registry;
import net.minecraft.registry.RegistryKey;
import net.minecraft.registry.RegistryKeys;
import net.minecraft.util.Identifier;

public class SampleMod implements ModInitializer {
    public static final String MOD_ID = "samplemod";

    // Comentario con palabras clave que NO deben tocarse: World, PlayerEntity, new Identifier("a", "b")
    public static final String DEBUG_LABEL = "SampleMod uses Identifier and Registries";

    public static final Item RUBY = new Item(new Item.Settings().maxCount(16).fireproof());
    public static final Block RUBY_BLOCK = new Block(AbstractBlock.Settings.create().requiresTool());

    @Override
    public void onInitialize() {
        Identifier rubyId = new Identifier(MOD_ID, "ruby");
        Identifier blockId = Identifier.of(MOD_ID, "ruby_block");
        Identifier vanillaRef = Identifier.ofVanilla("stone");

        RegistryKey<Item> itemKey = RegistryKey.of(RegistryKeys.ITEM, rubyId);
        Registry.register(Registries.ITEM, rubyId, RUBY);
        Registry.register(Registries.BLOCK, blockId, RUBY_BLOCK);
        Registry.register(Registries.ITEM, blockId, new BlockItem(RUBY_BLOCK, new Item.Settings()));

        FuelRegistry.INSTANCE.add(RUBY, 1600);
    }
}
