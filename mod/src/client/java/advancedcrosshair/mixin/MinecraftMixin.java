package advancedcrosshair.mixin;

import advancedcrosshair.CombatData;
import net.minecraft.client.Minecraft;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

@Mixin(Minecraft.class)
public class MinecraftMixin {

    // runTick runs once per frame, right after any game ticks that were due.
    @Inject(method = "runTick", at = @At("TAIL"))
    private void sendCombatData(boolean advanceGameTime, CallbackInfo ci) {
        CombatData.update((Minecraft) (Object) this);
    }
}
