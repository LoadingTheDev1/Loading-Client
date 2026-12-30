package advancedcrosshair;

import net.minecraft.client.Minecraft;
import net.minecraft.client.multiplayer.ClientPacketListener;
import net.minecraft.client.multiplayer.PlayerInfo;
import net.minecraft.client.player.LocalPlayer;
import net.minecraft.world.damagesource.DamageSource;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.entity.player.Player;

import java.util.ArrayDeque;
import java.util.Iterator;
import java.util.Locale;

// Tells the app what the SERVER says happened, for its log file: did our hit do damage,
// was it a crit, and when were we hit. Numbers only: no names, chat, server or coordinates.
// Everything here runs on the game thread.
public class HitReport {
    private static final long CRIT_WAIT_MS = 100L;   // the crit is reported right after the damage

    private static class Swing {
        int     number;
        int     targetId;
        long    sentMs;
        long    hitMs = -1L;
        boolean crit;
        boolean sprintHit;   // the hit that should have ended our sprint
    }

    private static final ArrayDeque<Swing> waiting = new ArrayDeque<>();
    private static LocalPlayer owner            = null;
    private static int         swings           = 0;
    private static long        hurtByPlayerMs   = 0L;

    // Called right before an attack is sent.
    public static void onAttack(LocalPlayer p, Entity target) {
        if (!(target instanceof LivingEntity)) return;
        float   charge     = p.getAttackStrengthScale(0.5F);
        boolean expectCrit = charge > 0.9F && p.fallDistance > 0.0D && !p.onGround() && CombatData.critPossible(p);
        double  distance   = Math.sqrt(target.getBoundingBox().distanceToSqr(p.getEyePosition()));

        Swing s    = new Swing();
        s.number   = ++swings;
        s.targetId = target.getId();
        s.sentMs   = System.currentTimeMillis();
        s.sprintHit = charge > 0.9F && CombatData.serverSprinting(p);
        waiting.add(s);

        // "E,ATTACK,number,targetIsPlayer,charge,expectCrit,onGround,fallDistance,serverSprint,distance,weaponTicks"
        CombatData.send(String.format(Locale.US, "E,ATTACK,%d,%d,%.2f,%d,%d,%.2f,%d,%.2f,%.1f\n",
            s.number,
            target instanceof Player ? 1 : 0,
            charge,
            expectCrit ? 1 : 0,
            p.onGround() ? 1 : 0,
            p.fallDistance,
            CombatData.serverSprinting(p) ? 1 : 0,
            distance,
            p.getCurrentItemAttackStrengthDelay()));
    }

    // The server says this entity took damage.
    public static void onDamage(LocalPlayer me, LivingEntity victim, DamageSource source) {
        long   now      = System.currentTimeMillis();
        Entity attacker = source.getEntity();

        if (victim == me) {
            boolean byPlayer = attacker instanceof Player && attacker != me;
            boolean falling  = byPlayer && !attacker.onGround() && attacker.getY() < attacker.yo;
            if (byPlayer) hurtByPlayerMs = now;
            if (falling)  CritState.openCounterWindow(now);
            boolean shot     = byPlayer && source.getDirectEntity() != attacker;    // an arrow or a thrown potion
            CombatData.send(String.format(Locale.US, "E,HURT,%d,%d,%d\n",
                byPlayer ? 1 : 0, falling ? 1 : 0, shot ? 1 : 0));
            return;
        }

        if (attacker != me) return;
        for (Swing s : waiting) {
            if (s.targetId == victim.getId() && s.hitMs < 0L) {
                s.hitMs = now;
                return;
            }
        }
    }

    // The server says this entity was hit by a crit. It doesn't say by whom, so it only
    // counts when it belongs to damage that was reported just before.
    public static void onCrit(LocalPlayer me, int entityId) {
        long now = System.currentTimeMillis();

        if (entityId == me.getId()) {
            if (now - hurtByPlayerMs < CRIT_WAIT_MS) {
                CritState.openCounterWindow(now);   // a crit means the attacker was falling
                CombatData.send("E,HURTCRIT\n");
            }
            return;
        }

        for (Swing s : waiting) {
            if (s.targetId == entityId && s.hitMs >= 0L && !s.crit) {
                s.crit = true;
                return;
            }
        }
    }

    // Once per frame: report the swings whose result is known by now.
    public static void update(Minecraft minecraft, LocalPlayer me) {
        if (me != owner) {      // other world, or respawned
            owner = me;
            waiting.clear();
        }
        if (waiting.isEmpty()) return;

        long now     = System.currentTimeMillis();
        long timeout = Math.clamp(2L * ping(minecraft, me) + 250L, 300L, 1000L);
        for (Iterator<Swing> it = waiting.iterator(); it.hasNext(); ) {
            Swing   s   = it.next();
            boolean hit = s.hitMs >= 0L;
            if (hit ? now - s.hitMs < CRIT_WAIT_MS : now - s.sentMs < timeout) continue;
            it.remove();
            if (!hit && s.sprintHit) CombatData.sprintHitFailed();
            // "E,RESULT,number,hit,crit,msUntilTheServerAnswered"
            CombatData.send(String.format(Locale.US, "E,RESULT,%d,%d,%d,%d\n",
                s.number, hit ? 1 : 0, s.crit ? 1 : 0, hit ? s.hitMs - s.sentMs : -1L));
        }
    }

    // Ping from the player list, -1 if unknown.
    public static int ping(Minecraft minecraft, LocalPlayer me) {
        ClientPacketListener connection = minecraft.getConnection();
        PlayerInfo info = connection == null ? null : connection.getPlayerInfo(me.getUUID());
        return info == null ? -1 : info.getLatency();
    }
}
