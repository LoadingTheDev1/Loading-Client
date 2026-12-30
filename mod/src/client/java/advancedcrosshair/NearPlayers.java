package advancedcrosshair;

import net.minecraft.client.Minecraft;
import net.minecraft.client.player.AbstractClientPlayer;
import net.minecraft.client.player.LocalPlayer;
import net.minecraft.util.Mth;
import net.minecraft.world.phys.Vec3;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

// Tells the app how far the crosshair is from the players close by. Only reports: the app
// moves the mouse.
public class NearPlayers {
    private static final double MAX_DISTANCE    = 5.0D;
    private static final int    MAX_PLAYERS     = 3;
    private static final long   MIN_SEND_GAP_NS = 4_000_000L;

    private static final List<AbstractClientPlayer> visible = new ArrayList<>();
    private static int     visibleTick = -1;
    private static long    lastSendNs  = 0L;
    private static boolean sentEmpty   = true;

    // Once per frame.
    public static void update(Minecraft minecraft, LocalPlayer p, boolean inGame) {
        long nowNs = System.nanoTime();
        if (nowNs - lastSendNs < MIN_SEND_GAP_NS) return;
        if (p.tickCount != visibleTick) {       // looking for walls every frame would be a waste
            visibleTick = p.tickCount;
            visible.clear();
            if (inGame) {
                for (AbstractClientPlayer other : minecraft.level.players()) {
                    if (other != p && other.isAlive() && !other.isSpectator() && !other.isInvisible()
                            && other.distanceTo(p) < MAX_DISTANCE && p.hasLineOfSight(other)) visible.add(other);
                }
                visible.sort((a, b) -> Float.compare(a.distanceTo(p), b.distanceTo(p)));
            }
        }
        if (visible.isEmpty() && sentEmpty) return;

        float  part = minecraft.getDeltaTracker().getGameTimeDeltaPartialTick(true);
        Vec3   eye  = p.getEyePosition(part);
        StringBuilder players = new StringBuilder();
        int count = 0;
        for (AbstractClientPlayer other : visible) {
            if (count == MAX_PLAYERS) break;
            Vec3   at   = other.getPosition(part);
            double x    = at.x - eye.x, z = at.z - eye.z;
            double half = other.getBbHeight() / 2.0D;
            double y    = at.y + half - eye.y;
            double flat = Math.max(0.3D, Math.sqrt(x * x + z * z));
            double yaw  = Mth.wrapDegrees(Math.toDegrees(Math.atan2(z, x)) - 90.0D - p.getYRot());
            double down = -Math.toDegrees(Math.atan2(y, flat)) - p.getXRot();
            int id = other.getUUID().hashCode();        // the same number as in CombatData
            if (count++ > 0) players.append(';');
            players.append(String.format(Locale.US, "%d:%.2f:%.2f:%.2f:%.2f:%.2f", id == 0 ? 1 : id,
                yaw,  Math.toDegrees(Math.atan2(other.getBbWidth() / 2.0D, flat)),
                down, Math.toDegrees(Math.atan2(half, flat)), flat));
        }
        lastSendNs = nowNs;
        sentEmpty  = count == 0;
        // "E,AIM,yaw,pitch,id:toTheSide:halfWidth:down:halfHeight:distance;..."   (degrees, blocks)
        CombatData.send(String.format(Locale.US, "E,AIM,%.3f,%.3f,%s\n", p.getYRot(), p.getXRot(), players));
    }
}
