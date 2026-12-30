package advancedcrosshair;

import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.client.gui.screens.inventory.AbstractContainerScreen;
import net.minecraft.network.protocol.game.ClientboundAnimatePacket;
import net.minecraft.world.inventory.Slot;

import java.lang.invoke.MethodHandle;
import java.lang.invoke.MethodHandles;
import java.lang.invoke.MethodType;
import java.lang.reflect.Field;
import java.lang.reflect.Method;

// The places where the game differs between 26.1 and 26.4. Looked up by name when the game
// runs, so that one jar works for all of them.
public class GameVersion {
    private static final MethodHandle SCREEN = screenGetter();
    private static final MethodHandle HIDDEN = hiddenGetter();

    // 4 up to 26.2, 1 since 26.3. Read from the running game: written as a normal constant,
    // the compiler would copy the number of the version it was built with into the jar.
    public static final int CRITICAL_HIT = criticalHit();

    // The open menu, null while playing.
    public static Screen screen(Minecraft minecraft) {
        try {
            return (Screen) SCREEN.invoke(minecraft);
        } catch (Throwable e) {
            throw new IllegalStateException(e);
        }
    }

    // HUD switched off with F1.
    public static boolean hudHidden(Minecraft minecraft) {
        try {
            return (boolean) HIDDEN.invoke(minecraft);
        } catch (Throwable e) {
            throw new IllegalStateException(e);
        }
    }

    // The slot under the mouse, null if there is none.
    public static Slot hoveredSlot(AbstractContainerScreen<?> screen) {
        try {
            Object hovered = Hovered.GETTER.invoke(screen);
            if (hovered == null || hovered instanceof Slot) return (Slot) hovered;
            return (Slot) Hovered.WIDGET_SLOT.invoke(hovered);
        } catch (Throwable e) {
            throw new IllegalStateException(e);
        }
    }

    // Its own class, so that this is only looked up once an inventory is open.
    private static class Hovered {
        static final MethodHandle GETTER;
        static final MethodHandle WIDGET_SLOT;      // null up to 26.3

        static {
            MethodHandles.Lookup lookup = MethodHandles.lookup();
            MethodHandle getter, slot = null;
            try {
                try {
                    Field field = AbstractContainerScreen.class.getDeclaredField("hoveredSlot");    // up to 26.3
                    field.setAccessible(true);
                    getter = lookup.unreflectGetter(field);
                } catch (NoSuchFieldException e) {
                    Method method = AbstractContainerScreen.class.getDeclaredMethod("getHoveredSlot");
                    method.setAccessible(true);
                    getter = lookup.unreflect(method);
                    slot   = lookup.unreflect(method.getReturnType().getMethod("slot"));
                }
            } catch (ReflectiveOperationException e) {
                throw new IllegalStateException("This Minecraft version is not supported", e);
            }
            GETTER      = getter;
            WIDGET_SLOT = slot;
        }
    }

    private static int criticalHit() {
        try {
            return ClientboundAnimatePacket.class.getField("CRITICAL_HIT").getInt(null);
        } catch (ReflectiveOperationException e) {
            throw new IllegalStateException("This Minecraft version is not supported", e);
        }
    }

    private static MethodHandle screenGetter() {
        MethodHandles.Lookup lookup = MethodHandles.publicLookup();
        try {
            try {
                return lookup.findGetter(Minecraft.class, "screen", Screen.class);            // 26.1
            } catch (NoSuchFieldException e) {
                Class<?> gui = Minecraft.class.getField("gui").getType();                     // 26.2 and newer
                return MethodHandles.filterReturnValue(
                    lookup.findGetter(Minecraft.class, "gui", gui),
                    lookup.findVirtual(gui, "screen", MethodType.methodType(Screen.class)));
            }
        } catch (ReflectiveOperationException e) {
            throw new IllegalStateException("This Minecraft version is not supported", e);
        }
    }

    private static MethodHandle hiddenGetter() {
        MethodHandles.Lookup lookup = MethodHandles.publicLookup();
        try {
            try {
                Class<?> options = Minecraft.class.getField("options").getType();
                return MethodHandles.filterReturnValue(                                       // 26.1
                    lookup.findGetter(Minecraft.class, "options", options),
                    lookup.findGetter(options, "hideGui", boolean.class));
            } catch (NoSuchFieldException e) {
                Class<?> gui = Minecraft.class.getField("gui").getType();                     // 26.2 and newer
                Class<?> hud = gui.getField("hud").getType();
                return MethodHandles.filterReturnValue(
                    MethodHandles.filterReturnValue(lookup.findGetter(Minecraft.class, "gui", gui),
                                                    lookup.findGetter(gui, "hud", hud)),
                    lookup.findVirtual(hud, "isHidden", MethodType.methodType(boolean.class)));
            }
        } catch (ReflectiveOperationException e) {
            throw new IllegalStateException("This Minecraft version is not supported", e);
        }
    }
}
