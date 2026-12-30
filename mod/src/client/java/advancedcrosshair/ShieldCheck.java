package advancedcrosshair;

import net.minecraft.client.player.LocalPlayer;
import net.minecraft.core.component.DataComponents;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.entity.player.Inventory;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.component.Weapon;
import net.minecraft.world.phys.Vec3;

// Is he blocking with a shield, and do we have something against it?
public class ShieldCheck {
    private static final int HOTBAR = 9;

    // A shield counts 5 ticks after it is raised, and only covers the side he looks at.
    static boolean blocksUs(LivingEntity target, LocalPlayer me) {
        if (target.getItemBlockingWith() == null) return false;
        Vec3 look = Vec3.directionFromRotation(0.0F, target.getYHeadRot());
        Vec3 toUs = me.position().subtract(target.position());
        return look.x * toUs.x + look.z * toUs.z > 0.0D;
    }

    static boolean blocks(ItemStack stack) {
        return stack.has(DataComponents.BLOCKS_ATTACKS);
    }

    // 1 to 9, 0 if there is none. The held one if that already disables shields.
    static int axeSlot(LocalPlayer me) {
        Inventory inventory = me.getInventory();
        int held = inventory.getSelectedSlot();
        if (disablesShields(inventory.getItem(held))) return held + 1;
        for (int i = 0; i < HOTBAR; i++) {
            if (disablesShields(inventory.getItem(i))) return i + 1;
        }
        return 0;
    }

    private static boolean disablesShields(ItemStack stack) {
        Weapon weapon = stack.get(DataComponents.WEAPON);
        return weapon != null && weapon.disableBlockingForSeconds() > 0.0F;
    }
}
