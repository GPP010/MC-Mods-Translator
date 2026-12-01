package com.example.samplemod;

import net.minecraft.entity.player.PlayerEntity;
import net.minecraft.item.Item;
import net.minecraft.item.ItemStack;
import net.minecraft.item.ItemUsageContext;
import net.minecraft.text.Text;
import net.minecraft.util.ActionResult;
import net.minecraft.util.Hand;
import net.minecraft.util.math.BlockPos;
import net.minecraft.world.World;

public class RubyWandItem extends Item {
    public RubyWandItem(Item.Settings settings) {
        super(settings);
    }

    @Override
    public ActionResult useOnBlock(ItemUsageContext context) {
        BlockPos above = context.getBlockPos().up();
        if (!context.getWorld().isClient) {
            context.getStack().decrement(1);
        }
        return super.useOnBlock(context);
    }

    public ActionResult interactWand(World world, PlayerEntity player, Hand hand) {
        ItemStack stack = player.getStackInHand(hand);
        if (!world.isClient) {
            if (!stack.hasCustomName()) {
                stack.setCustomName(Text.of("Ruby Wand"));
            }
            Text current = stack.getCustomName();
            var legacyNbt = stack.getNbt();
            if (current != null && legacyNbt == null) {
                return ActionResult.SUCCESS;
            }
        }
        return ActionResult.PASS;
    }
}
