package advancedcrosshair;

// The moment after a falling player hit us: they are about to land, so hit back.
public class CritState {
    public static final long COUNTER_WINDOW_MS = 350L;
    public static long counterWindowUntilMs = 0L;

    public static void openCounterWindow(long now) {
        counterWindowUntilMs = now + COUNTER_WINDOW_MS;
    }
}
