package advancedcrosshair;

import advancedcrosshair.mixin.LocalPlayerAccessor;
import net.minecraft.client.Minecraft;
import net.minecraft.client.Options;
import net.minecraft.client.player.LocalPlayer;
import net.minecraft.world.effect.MobEffects;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.EquipmentSlot;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.entity.ai.attributes.Attributes;
import net.minecraft.world.entity.player.Player;
import net.minecraft.world.phys.EntityHitResult;
import net.minecraft.world.phys.HitResult;

import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.util.Locale;

// Works out the combat state once per frame and sends it to the app.
// Called from the game loop, not the HUD: some clients (Lunar) only redraw the
// HUD 20 times a second, which made the app act on old data and click twice.
public class CombatData {
    private static final int  UDP_PORT                = port();
    private static final long SPACE_LIFTOFF_WINDOW_MS = 300L;
    private static final long HIT_TAKEN_WINDOW_MS     = 250L;
    private static final long JUMP_WAIT_MS            = 150L;
    private static final int  MAX_CRIT_WAIT_TICKS     = 7;            // a normal jump rises for 6
    private static final double STAYS_CLOSE           = 0.3D;         // three pieces of netherite armor
    private static final long MIN_SEND_GAP_NS         = 5_000_000L;   // max ~200/s unless something changed

    private static final EquipmentSlot[] ARMOR =
        { EquipmentSlot.HEAD, EquipmentSlot.CHEST, EquipmentSlot.LEGS, EquipmentSlot.FEET };

    private static DatagramSocket udpSocket;
    private static InetAddress    udpAddress;

    private static long    airborneStartMs        = 0L;
    private static boolean wasOnGround            = true;
    private static boolean isKnockbackAir         = false;
    private static boolean prevJumpDown           = false;
    private static long    lastSpacePressMs       = 0L;
    private static boolean spaceWasPressedPreLift = false;
    private static long    landedMs               = 0L;

    // Health-drop detection for "got hit" signal
    private static float prevHealth     = -1.0F;
    private static long  lastHitTakenMs = 0L;

    // Does the SERVER think we are sprinting? It decides about crits. A sprint hit ends
    // the sprint on the server. With sprint held (or toggle sprint) the client starts
    // again in the same tick and never tells the server, so later hits can crit.
    private static LocalPlayer sprintPlayer       = null;
    private static boolean     sprintTold         = false;
    private static boolean     sprintEndedByHit   = false;

    private static long lastSendNs = 0L;
    private static int  lastKey    = -1;
    private static int  lastPlayer = 0;

    static {
        try {
            udpSocket  = new DatagramSocket();
            udpAddress = InetAddress.getByName("127.0.0.1");
        } catch (Exception e) {
            udpSocket  = null;
            udpAddress = null;
        }
    }

    // Treat water/lava as ground — can't crit while submerged anyway,
    // and being stuck in state=1 blocks ground hits entirely.
    public static boolean onGround(LocalPlayer p) {
        return p.onGround() || p.isInWater() || p.isInLava();
    }

    public static boolean serverSprinting(LocalPlayer p) {
        boolean told = ((LocalPlayerAccessor) p).advancedcrosshair$sprintToldToServer();
        if (p != sprintPlayer || told != sprintTold) {     // the server was told something new
            sprintPlayer     = p;
            sprintTold       = told;
            sprintEndedByHit = false;
        }
        return told && !sprintEndedByHit;
    }

    // Called right before an attack is sent.
    public static void onAttack(LocalPlayer p, Entity target) {
        if (serverSprinting(p) && target instanceof LivingEntity && p.getAttackStrengthScale(0.5F) > 0.9F) {
            sprintEndedByHit = true;
        }
    }

    // The server says that hit did no damage (blocked, out of reach): then it didn't end the sprint.
    public static void sprintHitFailed() {
        sprintEndedByHit = false;
    }

    public static void update(Minecraft minecraft) {
        LocalPlayer player = minecraft.player;
        if (player == null || minecraft.level == null) return;
        HitReport.update(minecraft, player);
        PotionSlots.update(minecraft, player);

        Options options = minecraft.options;
        if (options == null || !options.getCameraType().isFirstPerson() || GameVersion.hudHidden(minecraft)) return;

        // True only while actually playing: window focused, no menu/chat/inventory open.
        boolean inGame = minecraft.isWindowActive() && minecraft.mouseHandler.isMouseGrabbed();
        NearPlayers.update(minecraft, player, inGame);

        boolean onGround = onGround(player);
        double  vy       = player.getDeltaMovement().y;
        long    now      = System.currentTimeMillis();

        // Health-drop detection — sets hit-taken flag for HIT_TAKEN_WINDOW_MS
        float curHealth = player.getHealth();
        if (prevHealth < 0) prevHealth = curHealth;
        if (curHealth < prevHealth - 0.01F) {
            lastHitTakenMs = now;
        }
        prevHealth = curHealth;
        boolean hitTaken = (now - lastHitTakenMs) < HIT_TAKEN_WINDOW_MS;

        // Spacebar tracking
        boolean jumpDown    = options.keyJump.isDown();
        boolean jumpClicked = jumpDown && !prevJumpDown;
        prevJumpDown = jumpDown;
        if (jumpClicked) {
            lastSpacePressMs       = now;
            spaceWasPressedPreLift = onGround;
        }

        // Liftoff detection
        if (wasOnGround && !onGround) {
            airborneStartMs = now;
            boolean recentSpacePress = (now - lastSpacePressMs) < SPACE_LIFTOFF_WINDOW_MS
                                       && spaceWasPressedPreLift;
            isKnockbackAir = !recentSpacePress && vy > 0.15D;
        }
        if (onGround) spaceWasPressedPreLift = false;
        if (onGround && !wasOnGround) landedMs = now;
        wasOnGround = onGround;
        long airborneMs = onGround ? 0L : (now - airborneStartMs);

        // 0.5F is what Player.attack uses, so "ready" here means full damage in game.
        float   cooldown      = player.getAttackStrengthScale(0.5F);
        boolean cooldownReady = cooldown >= 0.99F;
        boolean counterActive = now < CritState.counterWindowUntilMs;
        LivingEntity target   = targetedEntity(minecraft);
        boolean hasTarget     = target != null;

        // 0 = hit as soon as the sword is ready, 1 = wait, a crit is coming,
        // 2 = crit possible but sword not ready, 3 = crit now.
        // Only wait when a crit really is coming, otherwise the hit is thrown away.
        int critState = 0;
        boolean jumpSoon = jumpDown && now - Math.max(landedMs, lastSpacePressMs) < JUMP_WAIT_MS;
        if (!onGround) {
            if (!critPossible(player))                         critState = 0;
            else if (vy >= 0.0D)                               critState = ticksUntilFalling(vy) <= MAX_CRIT_WAIT_TICKS ? 1 : 0;
            else if (landsNextTick(player))                    critState = jumpDown ? 1 : 0;
            else if (player.fallDistance <= 0.0D)              critState = 1;   // top of the jump, crit starts next tick
            else                                               critState = cooldownReady ? 3 : 2;
        } else if (jumpSoon && player.onGround() && critPossible(player)) {
            // Jump is held, so the player lifts off again next tick: wait for the crit.
            // A sword's cooldown is as long as a jump (12 ticks), so taking the ground
            // hit here would make every following hit a ground hit too.
            // Only for a moment, so it still hits when the jump doesn't come (low ceiling).
            critState = 1;
        }

        boolean sprinting = serverSprinting(player);

        // Hitselect: we stand on the ground, and a hit that lifts us would let us crit on the
        // way down, so the app may wait for it. Not with jump held (the next jump gives the
        // crit), not against mobs, and only if we stay in reach.
        // Without netherite armor his hit throws us away before we fall: waiting for it
        // only gives him free hits.
        double  resistance = knockbackResistance(player);
        boolean liftCrit = !jumpDown
                && resistance >= STAYS_CLOSE
                && (player.onGround() || landsNextTick(player))
                && critPossible(player)
                && (target == null || target instanceof Player);

        boolean shieldUp = target != null && ShieldCheck.blocksUs(target, player);
        int     maceSlot = MacePick.slot(player, target, true);
        int     maceSure = MacePick.keepsCharge(player) ? maceSlot : MacePick.slot(player, target, false);

        // While we block, eat or draw a bow the game throws every click away.
        boolean usingItem = player.isUsingItem();
        boolean blocking  = usingItem && ShieldCheck.blocks(player.getUseItem());

        // Which player it is, so that the app can leave friends alone. A number made from the
        // id: never the name, and it stays the same after a respawn. 0 = not a player.
        int aimedPlayer = 0;
        if (target instanceof Player) {
            aimedPlayer = target.getUUID().hashCode();
            if (aimedPlayer == 0) aimedPlayer = 1;
        }

        // Send at once when something the app acts on changed, otherwise at most ~200/s.
        int key = critState
                | (hasTarget      ? 4   : 0)
                | (counterActive  ? 8   : 0)
                | (cooldownReady  ? 16  : 0)
                | (hitTaken       ? 32  : 0)
                | (inGame         ? 64  : 0)
                | (isKnockbackAir ? 128 : 0)
                | (sprinting      ? 256 : 0)
                | (liftCrit       ? 512 : 0)
                | (shieldUp       ? 1024 : 0)
                | (usingItem      ? 2048 : 0)
                | (blocking       ? 4096 : 0)
                | (maceSlot << 13)
                | (maceSure << 17);
        long nowNs = System.nanoTime();
        if (key == lastKey && aimedPlayer == lastPlayer && nowNs - lastSendNs < MIN_SEND_GAP_NS) return;
        lastKey    = key;
        lastPlayer = aimedPlayer;
        lastSendNs = nowNs;

        // UDP: "hasTarget,critState,counterActive,cooldown,airborneMs,isKnockback,hitTaken,inGame,ping,serverSprint,liftCrit,knockbackResistance,storedPotions,freeHotbarSlots,
        //       shieldUp,axeSlot,heldSlot,usingItem,aimedPlayer,blocking,
        //       pitch,healingPotionSlot,healingPotionsInHotbar,degreesPerMouseStep,health,speedLevel,maceSlot,maceSlotOnPaper\n"   (slots 1 to 9, 0 = none)
        send(String.format(Locale.US, "%d,%d,%d,%.2f,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%.2f,%d,%d,%.5f,%.1f,%d,%d,%d\n",
            hasTarget      ? 1 : 0,
            critState,
            counterActive  ? 1 : 0,
            cooldown,
            airborneMs,
            isKnockbackAir ? 1 : 0,
            hitTaken       ? 1 : 0,
            inGame         ? 1 : 0,
            HitReport.ping(minecraft, player),
            sprinting      ? 1 : 0,
            liftCrit       ? 1 : 0,
            Math.round(resistance * 100.0D),
            PotionSlots.stored(player),
            PotionSlots.freeSlots(player).length(),
            shieldUp       ? 1 : 0,
            ShieldCheck.axeSlot(player),
            player.getInventory().getSelectedSlot() + 1,
            usingItem      ? 1 : 0,
            aimedPlayer,
            blocking       ? 1 : 0,
            player.getXRot(),
            PotionSlots.hotbarSlot(player),
            PotionSlots.inHotbar(player),
            degreesPerStep(minecraft),
            player.getHealth(),
            speedLevel(player),
            maceSlot,
            maceSure));
    }

    // Another port for testing, so a test never reaches the real app.
    private static int port() {
        try {
            return Integer.parseInt(System.getenv("CROSSHAIR_TEST_PORT"));
        } catch (NumberFormatException e) {     // not set
            return 52301;
        }
    }

    static void send(String msg) {
        if (udpSocket == null) return;
        try {
            byte[] buf = msg.getBytes();
            udpSocket.send(new DatagramPacket(buf, buf.length, udpAddress, UDP_PORT));
        } catch (Exception ignored) {}
    }

    // The rules of Player.canCriticalAttack that don't depend on falling.
    static boolean critPossible(LocalPlayer p) {
        return !serverSprinting(p)
            && !p.onClimbable()
            && !p.isInWater() && !p.isInLava()
            && !p.isMobilityRestricted()
            && !p.isPassenger()
            && !p.getAbilities().flying
            && !p.hasEffect(MobEffects.LEVITATION)      // these two keep the fall distance at 0
            && !p.hasEffect(MobEffects.SLOW_FALLING);
    }

    // How far one step of the mouse turns the view, from the sensitivity in the options.
    private static double degreesPerStep(Minecraft minecraft) {
        double d = minecraft.options.sensitivity().get() * 0.6D + 0.2D;
        return d * d * d * 8.0D * 0.15D * (minecraft.options.invertMouseY().get() ? -1 : 1);
    }

    private static int speedLevel(LocalPlayer p) {
        var speed = p.getEffect(MobEffects.SPEED);
        return speed == null ? 0 : speed.getAmplifier() + 1;
    }

    // 0 to 1, added up from the armor: the server never tells the client the real value.
    private static double knockbackResistance(LocalPlayer p) {
        double[] sum = new double[1];
        for (EquipmentSlot slot : ARMOR) {
            p.getItemBySlot(slot).forEachModifier(slot, (attribute, modifier) -> {
                if (attribute.equals(Attributes.KNOCKBACK_RESISTANCE)) sum[0] += modifier.amount();
            });
        }
        return Math.clamp(sum[0], 0.0D, 1.0D);
    }

    private static int ticksUntilFalling(double vy) {
        int ticks = 0;
        while (vy >= 0.0D && ticks < 40) {
            vy = (vy - 0.08D) * 0.98D;
            ticks++;
        }
        return ticks;
    }

    // A click is only handled on the next tick. If the player lands on that tick, it is
    // too late: the hit counts as a normal ground hit.
    private static boolean landsNextTick(LocalPlayer p) {
        double vy = p.getDeltaMovement().y;
        return vy < 0.0D && !p.level().noCollision(p, p.getBoundingBox().move(0.0D, vy, 0.0D));
    }

    private static LivingEntity targetedEntity(Minecraft minecraft) {
        if (minecraft.hitResult != null &&
            minecraft.hitResult.getType() == HitResult.Type.ENTITY) {
            EntityHitResult hit = (EntityHitResult) minecraft.hitResult;
            return hit.getEntity() instanceof LivingEntity living ? living : null;
        }
        return null;
    }
}
