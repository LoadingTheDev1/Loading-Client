package advancedcrosshair;

import advancedcrosshair.mixin.ContainerScreenAccessor;
import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.screens.inventory.InventoryScreen;
import net.minecraft.client.player.LocalPlayer;
import net.minecraft.core.component.DataComponents;
import net.minecraft.world.effect.MobEffectInstance;
import net.minecraft.world.effect.MobEffects;
import net.minecraft.world.entity.player.Inventory;
import net.minecraft.world.inventory.Slot;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.item.alchemy.PotionContents;

import java.util.Locale;

// Tells the app where the healing potions are, for its potion refill. Only reports: the app
// moves the mouse and presses the keys.
public class PotionSlots {
    private static final int  HOTBAR          = 9;
    private static final int  MAIN_END        = 36;
    private static final int  MAX_POTIONS     = 9;             // more never fit in the hotbar
    private static final long MIN_SEND_GAP_NS = 20_000_000L;

    private static String lastMessage = "";
    private static long   lastSendNs  = 0L;

    static boolean isHealing(ItemStack stack) {
        if (!stack.is(Items.SPLASH_POTION)) return false;
        PotionContents contents = stack.get(DataComponents.POTION_CONTENTS);
        if (contents == null) return false;
        for (MobEffectInstance effect : contents.getAllEffects()) {
            if (effect.getEffect().equals(MobEffects.INSTANT_HEALTH)) return true;
        }
        return false;
    }

    // Healing potions in the inventory, without the hotbar.
    static int stored(LocalPlayer p) {
        int count = 0;
        for (int i = HOTBAR; i < MAIN_END; i++) {
            if (isHealing(p.getInventory().getItem(i))) count++;
        }
        return count;
    }

    // The first healing potion in the hotbar, 1 to 9, 0 = none.
    static int hotbarSlot(LocalPlayer p) {
        for (int i = 0; i < HOTBAR; i++) {
            if (isHealing(p.getInventory().getItem(i))) return i + 1;
        }
        return 0;
    }

    static int inHotbar(LocalPlayer p) {
        int count = 0;
        for (int i = 0; i < HOTBAR; i++) {
            if (isHealing(p.getInventory().getItem(i))) count++;
        }
        return count;
    }

    // The empty hotbar slots as digits, "038" = the first, fourth and ninth.
    static String freeSlots(LocalPlayer p) {
        StringBuilder free = new StringBuilder();
        for (int i = 0; i < HOTBAR; i++) {
            if (p.getInventory().getItem(i).isEmpty()) free.append(i);
        }
        return free.toString();
    }

    // Once per frame, sends only while the player's own inventory is open.
    public static void update(Minecraft minecraft, LocalPlayer p) {
        if (!(GameVersion.screen(minecraft) instanceof InventoryScreen screen)) {
            lastMessage = "";
            return;
        }
        ContainerScreenAccessor at = (ContainerScreenAccessor) screen;

        StringBuilder potions = new StringBuilder();
        int count = 0;
        for (Slot slot : screen.getMenu().slots) {
            int i = slot.getContainerSlot();
            if (count == MAX_POTIONS) break;
            if (!(slot.container instanceof Inventory) || i < HOTBAR || i >= MAIN_END) continue;
            if (!isHealing(slot.getItem())) continue;
            if (count++ > 0) potions.append(';');
            // The middle of the slot as a share of the window, whatever the GUI scale is.
            potions.append(String.format(Locale.US, "%d:%.4f:%.4f", i,
                (at.advancedcrosshair$left() + slot.x + 8.0D) / screen.width,
                (at.advancedcrosshair$top()  + slot.y + 8.0D) / screen.height));
        }

        Slot hovered = GameVersion.hoveredSlot(screen);
        int  mouseOn = hovered != null && hovered.container instanceof Inventory ? hovered.getContainerSlot() : -1;

        // "E,INV,windowActive,slotUnderTheMouse,freeHotbarSlots,slot:x:y;slot:x:y..."
        String message = String.format(Locale.US, "E,INV,%d,%d,%s,%s\n",
            minecraft.isWindowActive() ? 1 : 0, mouseOn, freeSlots(p), potions);
        long nowNs = System.nanoTime();
        if (message.equals(lastMessage) && nowNs - lastSendNs < MIN_SEND_GAP_NS) return;
        lastMessage = message;
        lastSendNs  = nowNs;
        CombatData.send(message);
    }
}
