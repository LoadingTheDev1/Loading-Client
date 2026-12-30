package advancedcrosshair.mixin;

import advancedcrosshair.HitReport;
import net.minecraft.client.Minecraft;
import net.minecraft.client.player.LocalPlayer;
import net.minecraft.world.damagesource.DamageSource;
import net.minecraft.world.entity.LivingEntity;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

// handleDamageEvent runs on the client when the server reports damage, so it works in
// multiplayer. (hurtServer, used before, only runs on the server, so only in singleplayer.)
@Mixin(LivingEntity.class)
public class PlayerMixin {

    @Inject(method = "handleDamageEvent", at = @At("HEAD"))
    private void onDamageReported(DamageSource source, CallbackInfo ci) {
        LocalPlayer me = Minecraft.getInstance().player;
        if (me != null) HitReport.onDamage(me, (LivingEntity) (Object) this, source);
    }
}
