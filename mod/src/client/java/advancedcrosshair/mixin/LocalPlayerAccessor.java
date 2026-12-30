package advancedcrosshair.mixin;

import net.minecraft.client.player.LocalPlayer;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.gen.Accessor;

@Mixin(LocalPlayer.class)
public interface LocalPlayerAccessor {

    // The sprint state the client last told the server.
    @Accessor("wasSprinting")
    boolean advancedcrosshair$sprintToldToServer();
}
