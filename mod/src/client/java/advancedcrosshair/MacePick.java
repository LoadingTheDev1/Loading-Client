package advancedcrosshair;

import net.minecraft.client.player.LocalPlayer;
import net.minecraft.core.Holder;
import net.minecraft.core.component.DataComponents;
import net.minecraft.world.effect.MobEffectInstance;
import net.minecraft.world.effect.MobEffects;
import net.minecraft.world.entity.EquipmentSlot;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.entity.ai.attributes.Attribute;
import net.minecraft.world.entity.ai.attributes.Attributes;
import net.minecraft.world.entity.player.Inventory;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.item.enchantment.Enchantment;
import net.minecraft.world.item.enchantment.Enchantments;
import net.minecraft.world.item.enchantment.ItemEnchantments;

// Would this hit do more with a mace from the hotbar? With slot and hit in the same tick the game
// uses the damage and the charge of the old weapon, but the enchantments and the smash of the mace.
// Paper servers take that away (update-equipment-on-player-actions): there the mace hits with its own
// damage and slow charge, so no crit, and mostly only the smash is left.
// Only reports the slot: the app presses the keys.
public class MacePick {
    private static final int    HOTBAR      = 9;
    private static final java.util.Set<String> OLD_RULE =
        java.util.Set.of("vanilla", "fabric", "quilt", "forge", "neoforge");
    private static final EquipmentSlot[] ARMOR =
        { EquipmentSlot.HEAD, EquipmentSlot.CHEST, EquipmentSlot.LEGS, EquipmentSlot.FEET };
    private static final double SMASH_FALL  = 1.5D;
    private static final double MACE_CHARGE = 0.2D + 0.8D * 0.375D * 0.375D;     // a sword's full charge is 3/8 of a mace's
    private static final double WORTH_IT    = 1.05D;      // the sword charges a bit later after a swap

    // Only the game's own servers and the mod loaders surely keep the old rule. Anything else may be Paper.
    static boolean keepsCharge(LocalPlayer me) {
        String brand = me.connection.serverBrand();
        return brand != null && OLD_RULE.contains(brand.toLowerCase(java.util.Locale.ROOT));
    }

    // 1 to 9, 0 = stay with the weapon in the hand.
    static int slot(LocalPlayer me, LivingEntity target, boolean keeps) {
        Inventory inventory = me.getInventory();
        ItemStack held = inventory.getItem(inventory.getSelectedSlot());
        if (target == null || held.isEmpty() || held.is(Items.MACE) || !held.has(DataComponents.WEAPON)) return 0;
        double strength = strength(me, held);
        int    best = 0;
        double most = damage(me, target, held, strength, true) * WORTH_IT;
        for (int i = 0; i < HOTBAR; i++) {
            ItemStack stack = inventory.getItem(i);
            if (!stack.is(Items.MACE)) continue;
            double damage = damage(me, target, stack, keeps ? strength : strength(me, stack) * MACE_CHARGE, keeps);
            if (damage > most) {
                most = damage;
                best = i + 1;
            }
        }
        return best;
    }

    // The rules of Player.attack, MaceItem and CombatRules. Without his Protection: it takes the
    // same share from both weapons.
    private static double damage(LocalPlayer me, LivingEntity target, ItemStack stack, double strength, boolean charged) {
        double base = strength;
        double fall = me.fallDistance;
        if (stack.is(Items.MACE) && fall > SMASH_FALL && !me.isFallFlying()) {
            base += fall <= 3.0D ? 4.0D * fall : fall <= 8.0D ? 12.0D + 2.0D * (fall - 3.0D) : 14.0D + fall;
            base += 0.5D * level(stack, Enchantments.DENSITY) * fall;
        }
        if (charged && fall > 0.0D && !me.onGround() && CombatData.critPossible(me)) base *= 1.5D;
        int sharpness = level(stack, Enchantments.SHARPNESS);
        double total  = base + (sharpness > 0 ? 0.5D + 0.5D * sharpness : 0.0D);
        double armor  = worn(target, Attributes.ARMOR);
        double tough  = 2.0D + worn(target, Attributes.ARMOR_TOUGHNESS) / 4.0D;
        double share  = Math.max(armor * 0.2D, Math.min(20.0D, armor - total / tough)) / 25.0D;
        return total * (1.0D - Math.max(0.0D, share - 0.15D * level(stack, Enchantments.BREACH)));
    }

    // The damage of the weapon with Strength and Weakness. The client's own total leaves the weapon out.
    private static double strength(LocalPlayer me, ItemStack held) {
        double[] sum = { 1.0D };
        held.forEachModifier(EquipmentSlot.MAINHAND, (attribute, modifier) -> {
            if (attribute.equals(Attributes.ATTACK_DAMAGE)) sum[0] += modifier.amount();
        });
        MobEffectInstance strong = me.getEffect(MobEffects.STRENGTH);
        MobEffectInstance weak   = me.getEffect(MobEffects.WEAKNESS);
        if (strong != null) sum[0] += 3.0D * (strong.getAmplifier() + 1);
        if (weak   != null) sum[0] -= 4.0D * (weak.getAmplifier() + 1);
        return Math.max(0.0D, sum[0]);
    }

    // Added up from what he wears: the total doesn't always reach the client.
    private static double worn(LivingEntity target, Holder<Attribute> which) {
        double[] sum = new double[1];
        for (EquipmentSlot slot : ARMOR) {
            target.getItemBySlot(slot).forEachModifier(slot, (attribute, modifier) -> {
                if (attribute.equals(which)) sum[0] += modifier.amount();
            });
        }
        return sum[0];
    }

    private static int level(ItemStack stack, net.minecraft.resources.ResourceKey<Enchantment> which) {
        ItemEnchantments all = stack.getOrDefault(DataComponents.ENCHANTMENTS, ItemEnchantments.EMPTY);
        for (Holder<Enchantment> enchantment : all.keySet()) {
            if (enchantment.is(which)) return all.getLevel(enchantment);
        }
        return 0;
    }
}
