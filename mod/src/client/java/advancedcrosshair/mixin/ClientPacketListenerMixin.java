package advancedcrosshair.mixin;

import advancedcrosshair.GameVersion;
import advancedcrosshair.HitReport;
import net.minecraft.client.Minecraft;
import net.minecraft.client.multiplayer.ClientPacketListener;
import net.minecraft.client.player.LocalPlayer;
import net.minecraft.network.protocol.game.ClientboundAnimatePacket;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

@Mixin(ClientPacketListener.class)
public class ClientPacketListenerMixin {

    @Inject(method = "handleAnimate", at = @At("HEAD"))
    private void onCritReported(ClientboundAnimatePacket packet, CallbackInfo ci) {
        // The game calls this twice: first on the network thread, then on its own.
        Minecraft minecraft = Minecraft.getInstance();
        if (!minecraft.isSameThread()) return;

        LocalPlayer me = minecraft.player;
        if (me != null && packet.getAction() == GameVersion.CRITICAL_HIT) {
            HitReport.onCrit(me, packet.getId());
        }
    }
}
