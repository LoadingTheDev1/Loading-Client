"""
Loading Client: times sword hits so that they crit
GUI with live-adjustable sliders for all tuning values.
"""

import socket
import struct
import time
import random
import ctypes
import ctypes.wintypes
import json
import threading
import logging
import math
import os
import queue
import re
import sys
import tkinter as tk
import tkinter.font as tkfont
import webbrowser
import winsound

from PIL import Image, ImageDraw, ImageTk

VK_RBUTTON        = 0x02
VK_MBUTTON  = 0x04
VK_XBUTTON1 = 0x05
VK_XBUTTON2 = 0x06
VK_SPACE    = 0x20
VK_S        = 0x53
VK_E        = 0x45
VK_ESCAPE   = 0x1B
VK_DELETE   = 0x2E

def _clock() -> float:
    """Seconds. Finer than time.time(), and setting the Windows clock doesn't move it."""
    return time.perf_counter() + 1000.0     # so that 0.0 always means long ago

# ---------------------------------------------------------------------------
# Windows timer resolution fix
# ---------------------------------------------------------------------------
try:
    ctypes.windll.winmm.timeBeginPeriod(1)
except Exception:
    pass

# ---------------------------------------------------------------------------
# Static config
# ---------------------------------------------------------------------------
APP_NAME          = "Loading Client"
APP_VERSION       = "1.35.0"

UDP_PORT          = int(os.environ.get("CROSSHAIR_TEST_PORT", "52301"))
LOOP_SLEEP        = 0.0002

DEBOUNCE_MIN      = 0.08
DEBOUNCE_MAX      = 0.40
DEBOUNCE_FALLBACK = 0.10

FALLDIR_WARMUP_MS = 35
PSELECT_STAB_MS   = 15

# Priority select
TRADE_WINDOW      = 0.90       # he hit us this recently = we are trading hits
SWORD_CYCLE       = 0.60       # he can't hit again sooner than this
LIFT_GRACE        = 0.12       # his hit lifts us off the ground within this time
AIM_SLIP          = 0.25       # aim off him for longer than this = start over
AIM_FLICKER       = 0.03       # aim off him for longer than this ends the wait
NEW_FIGHT         = 3.0        # no click for this long = a new fight

# Human timing
FULL_CHARGE       = 0.99
EARLY_CHARGE      = 0.915      # one tick before full; a crit needs more than 0.9
RHYTHM            = 0.25       # this share of hits may come that early even at 0%
OUT_OF_SIGHT      = 0.50       # aim off him for longer than this = a full new reaction
SLIPPED           = 0.06       # shorter gaps in the aim need no reaction at all

# The mod sends one packet per frame. If none arrive for this long (F1, F5,
# left the world, game closed) the last values are thrown away.
STALE_AFTER       = 0.25

# After a click, wait until the mod reports the cooldown reset before clicking
# again (at most this long), so old data can't cause a double click.
RESET_TIMEOUT     = 0.25

# The game handles clicks once per tick. A click right after a tick waits almost 50 ms,
# and if he slips out of the crosshair until then it hits air: the whole charge is lost.
# The mod's charge value only changes on a tick, so that shows when the next one comes,
# and the click can wait until just before it. The hit still lands on the same tick.
# A click in the last moment before a tick is too late for it and waits for the next one.
TICK              = 0.05
TICK_SLACK        = 0.014      # the change is seen up to one frame late
TICK_TRUST        = 2.0        # without a change for this long the guess is too old
TICK_FITS         = 4          # this many changes must fit first
TICK_TOO_LATE     = 1.2        # frames before the tick, measured in the game
TICK_MARGIN       = 0.004      # click this much earlier than one and a half frames before it
TICK_MARGIN_MAX   = 0.030

# Misses on purpose: a swing into the air right after a hit, when it costs almost no charge
MISS_FROM         = 0.02       # seconds after the hit
MISS_UNTIL        = 0.22
MISS_DEBT_MAX     = 2.0

# The game only looks at the jump key once per tick (50 ms). Always over two ticks: nobody
# taps a key for just one, and Intave counts exactly that right after a hit. We are in the
# air by then, so a longer press changes nothing.
SPACE_HOLD        = (0.105, 0.17)   # a new value each time
HURT_FRESH        = 0.06       # a jump reset later than this after his hit is too late

# Sprint stop: a sprinting player can't crit. Tapping S in the air ends the sprint, and it
# starts again by itself afterwards (sprint held or on toggle).
STOP_FROM_MS      = (150, 230) # in the air this long (a new value each time): we fall soon
STOP_UNTIL_MS     = 480        # after this we land before the crit
STOP_CHARGE       = 0.70       # the sword is ready in at most four ticks
STOP_MAX          = 0.25       # let go of S after this long, hit or not
STOP_RELEASE      = (0.0, 0.05) # let go of S this long after the hit (a new value each time)
STOP_AIM          = 0.10       # only with him in the crosshair this recently

# Hotbar swap: the slot key and the click must reach the game in the same tick. The game
# looks at the slot first, and only takes the charge away later in that tick.
HURT_IMMUNE       = 0.50       # after a hit he can't be hurt for ten ticks: a server may ignore the axe too
RESULT_WAIT       = 0.15       # the server's answer to a hit takes this long, plus the ping
SHIELD_OFF        = 5.0        # an axe takes his shield away for this long
SWAP_AIM_WAIT     = 0.15       # wait this long for him to be in the crosshair
FULL_HEALTH       = 20.0
KEY_GAP           = 0.15   # Triggerbot key up for less than this: tapping it, not letting go

# Potion refill: open the inventory, point at a potion, press the number of a free hotbar slot
REFILL_OPEN_MAX   = 0.60       # give up if the inventory isn't open after this long
THROW_STEP_MAX    = 0.25       # give up if the game doesn't react to one step this long
AIM_REACH         = 4.5        # blocks, a hit reaches 3
AIM_FIGHT         = 0.6        # seconds after the Triggerbot key was let go: many tap it
AIM_HAND          = 8.0        # degrees per second: slower than this, the player's mouse stands still
AIM_HAND_HOLD     = 0.15       # ...and this long after it moved, it still counts as moving
REFILL_FIRST      = (0.11, 0.15) # seconds from the open inventory to the first potion: before that, the
                               # server still thinks we are walking (set off Grim's MultiActionsC)
REFILL_STEP_MAX   = 0.40       # ...or if the game doesn't react to one step this long

# ---------------------------------------------------------------------------
# Runtime settings — modified live by GUI sliders
# ---------------------------------------------------------------------------
class Settings:
    enabled            = True
    jump_reset_enabled = True
    pselect_enabled    = False     # costs more than it gives, see the logs of 1.5.2 and 1.6.0
    miss_log           = True

    # Click tuning
    click_hold_min_ms  = 2.0       # ms
    click_hold_max_ms  = 5.0       # ms
    ground_jitter_ms   = 15.0      # max gaussian jitter on ground hits
    debounce_factor    = 0.16      # debounce = this * measured weapon cycle
    pselect_normal_ms   = 0.0     # longest wait for his hit when he hasn't hit us lately
    pselect_chain_ms    = 60.0    # longest wait while trading hits
    # Changes nothing in practice: a crit depends on our own movement, which reaches the
    # server in the same order as the hit, whatever the ping. Every crit is past the 35 ms anyway.
    ping_ms             = 0.0

    # Jump reset tuning
    jump_chance_pct    = 40.0      # % chance to actually fire on each hit
    jump_accuracy_ms   = 20.0      # max gaussian delay before pressing space
    jump_cooldown_ms   = 400.0     # min ms between resets
    jump_skip_shots    = True      # not after arrows and other things that fly

    # Tap S in the air so that the hit on the way down is a crit
    stop_sprint_enabled = True

    # Hotbar swap
    swap_enabled       = False
    swap_to_slot       = 2         # hotbar slot to swap to (1-9)
    swap_main_slot     = 1         # hotbar slot to return to (1-9)
    swap_cooldown_ms   = 500.0     # min ms between swaps
    swap_back_ms       = 70.0      # average time on the other slot, never less than a tick
    shield_swap_enabled = True     # hits a raised shield with the axe from the hotbar
    mace_enabled        = True     # hits with the mace from the hotbar when that does more damage
    mace_chance_pct     = 100.0    # % of those hits
    mace_all_servers    = False    # count on attribute swaps on every server (Paper blocks them unless told otherwise)
    mace_back_ms        = 65.0     # average time on the mace, never less than a tick
    shield_own_enabled  = False    # ...and lowers our own shield for that, else it waits until we do

    # Potion refill
    refill_enabled     = True
    throw_enabled      = True      # throws a healing potion where we look
    throw_all_enabled  = False     # one press throws as many potions as we need
    throw_auto_enabled = False     # ...looks down for it and back up
    throw_angle_low    = 66.0      # degrees below straight ahead, each throw a new value from here...
    throw_angle_high   = 74.0      # ...to here
    throw_turn_ms      = 40.0      # looking down takes this long on average, looking back too
    refill_delay_ms    = 70.0      # average pause before each potion

    # Never attacks players marked as friends
    friends_enabled    = True

    # Helps to stay on him
    aim_enabled          = True
    aim_strength         = 40.0    # %
    aim_angle            = 30.0    # degrees between him and the crosshair
    aim_vertical_enabled = False

    # Windows key codes, 0 = no key. The first four do something, the others switch a module.
    trigger_key        = VK_XBUTTON2
    swap_key           = VK_XBUTTON1
    refill_key         = 0x52      # R
    throw_key          = 0x58      # X
    friend_key         = VK_MBUTTON
    pselect_key        = 0
    shield_key         = 0
    sprint_key         = 0
    jump_key           = 0
    aim_key            = 0
    mace_key           = 0

    # 0 = act the moment a hit is possible, 100 = as slow and uneven as a person
    human_pct          = 0.0
    shield_delay_ms    = 0.0       # Shield Breaker: average wait before the axe

    # Swings into the air on purpose, per 100 hits. Without them Intave notices that we
    # almost never miss: at 8 it had nothing to say about that.
    miss_per_100       = 8.0

    # How it looks. Kept in list.json, not in the log.
    ui_list            = False     # the active modules on top of the game
    ui_header          = True      # ...with the logo above them
    ui_list_size       = 100.0     # %
    ui_list_opacity    = 100.0     # %
    ui_list_live       = True      # the list also moves while playing
    ui_animations      = True
    ui_accent          = "#1f7fdb"
    ui_hidden          = True      # screen shares, recordings and screenshots don't see the windows
    ui_discord         = False     # "Playing Loading Client" on the Discord profile
    ui_discord_id      = ""        # Application ID from Discord's developer page

settings = Settings()

ACTION_KEYS = ("trigger_key", "swap_key", "refill_key", "throw_key", "friend_key")
SWITCH_KEYS = {"pselect_key": "pselect_enabled", "shield_key": "shield_swap_enabled",
               "sprint_key": "stop_sprint_enabled", "jump_key": "jump_reset_enabled",
               "aim_key": "aim_enabled", "mace_key": "mace_enabled"}
ALL_KEYS    = (*ACTION_KEYS, *SWITCH_KEYS)

# ---------------------------------------------------------------------------
# Win32
# ---------------------------------------------------------------------------
user32 = ctypes.windll.user32

def _gauss_jitter(max_ms: float) -> float:
    """Returns seconds. Gaussian centered at max/2, clamped to [0, max]."""
    if max_ms <= 0:
        return 0.0
    return max(0.0, min(max_ms, random.gauss(max_ms / 2, max_ms / 4))) / 1000.0

def _human_delay(mean_ms: float, spread_ms: float) -> float:
    """Returns seconds."""
    return max(0.0, random.gauss(mean_ms, spread_ms)) / 1000.0

def _click(jitter_ms: float = 0.0, slot: int = 0) -> bool:
    """Returns False if the target was gone after the jitter (no click then). slot = hit with this one."""
    if jitter_ms > 0:
        time.sleep(_gauss_jitter(jitter_ms))
        # A swing at air resets the cooldown and blocks attacking for 10 ticks.
        if not (_has_target and _in_game):
            return False
    if slot:        # the game reads the slot keys before the mouse, so both fit in one tick
        _tap(0x30 + slot)
    user32.mouse_event(0x0002, 0, 0, 0, 0)
    hold_ms = random.uniform(settings.click_hold_min_ms, settings.click_hold_max_ms)
    time.sleep(hold_ms / 1000.0)
    user32.mouse_event(0x0004, 0, 0, 0, 0)
    return True

def _tap(vk: int) -> None:
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, 0x0002, 0)

def _swap_back_delay(average_ms: float) -> float:
    """Seconds. The game needs one whole tick to see the hit."""
    return TICK + random.uniform(0.0, max(0.0, 2 * (average_ms / 1000.0 - TICK)))

class _RightButton:
    """Lets go of the right mouse button for the player and presses it again afterwards, but only
    if they still hold it. Windows forgets the real button once we let go, so meanwhile the
    mouse itself is asked (raw input, where our own clicks have no device)."""
    def __init__(self) -> None:
        w = self._win = ctypes.WinDLL("user32")
        w.CreateWindowExW.restype  = ctypes.c_void_p
        w.CreateWindowExW.argtypes = [ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32,
                                      *[ctypes.c_int] * 4, *[ctypes.c_void_p] * 4]
        w.DestroyWindow.argtypes   = [ctypes.c_void_p]
        w.PeekMessageW.argtypes    = [ctypes.c_void_p, ctypes.c_void_p, *[ctypes.c_uint] * 3]
        w.GetRawInputData.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
        self._window = w.CreateWindowExW(0, "Static", None, 0, 0, 0, 0, 0, -3, None, None, None)
        self.held    = True
        self.ready   = bool(self._window) and self._listen(0x100, self._window)

    def _listen(self, flags: int, window) -> bool:
        device = struct.pack("HHIQ", 1, 2, flags, window or 0)
        return bool(self._win.RegisterRawInputDevices(device, 1, len(device)))

    def update(self) -> bool:
        msg, data = ctypes.wintypes.MSG(), ctypes.create_string_buffer(64)
        while self._win.PeekMessageW(ctypes.byref(msg), self._window, 0xFF, 0xFF, 1):
            size = ctypes.c_uint(64)
            if self._win.GetRawInputData(msg.lParam, 0x10000003, data, ctypes.byref(size), 24) != 48:
                continue
            device, buttons = struct.unpack_from("Q", data, 8)[0], struct.unpack_from("H", data, 28)[0]
            if device and buttons & 0x0C:
                self.held = bool(buttons & 0x04)
        return self.held

    def let_go(self) -> None:
        user32.mouse_event(0x0010, 0, 0, 0, 0)

    def restore(self) -> None:
        if self.update() and _in_game:      # in a menu it would be a click
            user32.mouse_event(0x0008, 0, 0, 0, 0)
            time.sleep(0.002)
            if not self.update():           # they let go at this very moment
                self.let_go()

    def close(self) -> None:
        self._listen(0x1, None)
        if self._window:
            self._win.DestroyWindow(self._window)

def _own_shield() -> bool:
    """The player holds up their own shield with the right mouse button, and we may lower it."""
    return settings.shield_own_enabled and _blocking and bool(user32.GetAsyncKeyState(VK_RBUTTON) & 0x8000)

def _back_to(back: int, away: int) -> None:
    """Back to the first slot, and makes sure of it: with both keys in one tick, the game takes
    them in the order of the slots and could stay on the other one. So not before the game has
    really changed to the other slot, which takes longer when it stutters."""
    _wait_for(lambda: _held_slot != back, 5 * TICK)
    if _held_slot not in (0, back, away):
        return                      # the player already took another one
    for _ in range(3):
        _tap(0x30 + back)
        until = _clock() + 3 * TICK
        while _held_slot != back and _clock() < until:
            time.sleep(LOOP_SLEEP)
        if _held_slot != away:      # it worked, the player took another one, or the mod is too old
            return
        log.debug("SWAP still on the other slot, trying again")

def _do_swap(shield: bool = False) -> None:
    """Hits with another hotbar slot. shield = by itself, because he holds up a shield."""
    global _swap_active, _axed_at, _axed_player, _swap_cooldown
    _swap_active = True
    button, clicked = None, 0.0
    try:
        with _lock:
            to, back = ((_axe_slot, _held_slot) if shield else
                        (int(settings.swap_to_slot), int(settings.swap_main_slot)))
        if shield:
            time.sleep(_human_delay(settings.shield_delay_ms, settings.shield_delay_ms / 2))
        until = _clock() + SWAP_AIM_WAIT
        while True:
            now = _clock()
            with _lock:
                can_act   = settings.enabled and _in_game and now - _last_packet < STALE_AFTER
                target    = _has_target and not _using_item and (_shield_up or not shield)
                # Many players tap the key quickly instead of holding it: a short gap is no stop.
                gone      = shield and not (_shield_up and (_active or now - _released_at < KEY_GAP))
                till_tick = _till_tick(now)
                frame     = _frame
            if not can_act or gone or now > until:
                return
            # The game ignores every hit while we block ourselves.
            if shield and button is None and _has_target and _own_shield():
                button = _RightButton()
                until += 2 * TICK
                if button.ready:
                    button.let_go()
                    log.debug("SHIELD own one down for the axe")
            if target and (not till_tick or TICK_TOO_LATE * frame <= till_tick
                           <= 1.5 * frame + TICK_MARGIN):
                break
            time.sleep(LOOP_SLEEP)
        if shield:
            with _lock:
                _axed_at, _axed_player = _clock(), _aimed_player
                hit_ago = min(_axed_at - _last_damage, 9.999) * 1000
        if to == back:          # already holding it
            clicked = _clock()
            _click()
            log.debug("SHIELD hit, tick=%dms", till_tick * 1000)
            return
        # Slot and hit in the same tick. With a tick in between the hit has no charge, and one
        # like that while sprinting set off Grim's movement check.
        _tap(0x30 + to)
        clicked = _clock()
        _click()
        stay = _swap_back_delay(settings.swap_back_ms)
        time.sleep(stay)
        _back_to(back, to)
        log.debug("%s hit, tick=%dms back after %dms%s", "SHIELD-SWAP" if shield else "SWAP",
                  till_tick * 1000, stay * 1000, f" last-damage={hit_ago:.0f}ms" if shield else "")
    finally:
        if button:
            if button.ready:
                button.restore()
            button.close()
        # No hit, or the player raised their own shield just before it: try again at once.
        if shield and (not clicked or (_using_item and not button and _last_attack < clicked)):
            _swap_cooldown = 0.0
            if clicked:
                _axed_at = 0.0
                log.debug("SHIELD axe ignored, our own shield was up")
        _swap_active = False

def _mace_back(back: int, away: int, hit_at: float) -> None:
    """The sword again, a moment after a hit with the mace."""
    global _swap_active, _maced
    try:
        stay = _swap_back_delay(settings.mace_back_ms)
        time.sleep(max(0.0, hit_at + stay - _clock()))
        _back_to(back, away)
        log.debug("MACE slot %d back after %dms, fall damage or Breach", away, (_clock() - hit_at) * 1000)
    finally:
        _swap_active = _maced = False

def _axe_ready(now: float) -> bool:
    """False while he is still protected by our last hit: then the axe can do nothing."""
    waiting = not _answered and now - _last_attack < RESULT_WAIT + max(_ping, 0) / 1000.0
    since   = _last_attack if waiting else _last_damage
    # One tick to spare: without it the axe sometimes came a tick too early in the test game.
    return now - since >= HURT_IMMUNE + TICK

def _watch_shield(now: float) -> None:
    """Writes down when he raises and lowers his shield, and whether the axe worked."""
    global _shield_since, _shield_player, _axed_at
    ago = now - _axed_at
    if _shield_up and not _shield_since:
        _shield_since, _shield_player = now, _aimed_player
        # A shield hit by an axe can't come back this early.
        failed = 0.3 < ago < SHIELD_OFF - 0.3 and _aimed_player == _axed_player
        if _active or failed:
            log.debug("SHIELD up%s", f", {ago * 1000:.0f}ms after the axe: THE AXE FAILED" if failed else "")
        if failed:
            _axed_at = 0.0
    elif _shield_since and not _shield_up and _aimed_player == _shield_player:
        if _active or ago < 1.0:
            log.debug("SHIELD down after %dms%s", (now - _shield_since) * 1000,
                      f", {ago * 1000:.0f}ms after the axe" if ago < 1.0 else "")
        _shield_since = 0.0
    elif _shield_up and _shield_since < _axed_at and 0.4 < ago < SHIELD_OFF and _aimed_player == _axed_player:
        log.debug("SHIELD still up %.0fms after the axe: THE AXE FAILED", ago * 1000)
        _axed_at = 0.0
    elif _shield_since and _aimed_player and _aimed_player != _shield_player:
        _shield_since = 0.0

def _inventory(now: float) -> "tuple | None":
    """(slot under the mouse, free hotbar slots, potions), None if it isn't open."""
    with _lock:
        fresh = now - _inv_time < STALE_AFTER and not _in_game
        return _inv if fresh else None

def _wait_for(check, longest: float) -> bool:
    until = _clock() + longest
    while _clock() < until:
        if check():
            return True
        time.sleep(0.001)
    return False

def _point_at(x: float, y: float) -> None:
    """Moves the mouse. x and y are shares of the game window."""
    window = user32.GetForegroundWindow()
    rect, corner = ctypes.wintypes.RECT(), ctypes.wintypes.POINT(0, 0)
    user32.GetClientRect(window, ctypes.byref(rect))
    user32.ClientToScreen(window, ctypes.byref(corner))
    user32.SetCursorPos(corner.x + round(x * rect.right), corner.y + round(y * rect.bottom))

def _move_potion(slot: int, x: float, y: float, free: int) -> bool:
    """Puts one potion into a free hotbar slot. Returns whether that worked."""
    def pointing():
        inv = _inventory(_clock())
        if not inv or inv[0] == slot:
            return True
        _point_at(x, y)
        time.sleep(0.004)
        return False

    def arrived():
        inv = _inventory(_clock())
        return not inv or free not in inv[1]

    if not _wait_for(pointing, REFILL_STEP_MAX) or not _inventory(_clock()):
        return False
    _tap(0x31 + free)
    return _wait_for(arrived, REFILL_STEP_MAX) and _inventory(_clock()) is not None

def _look_to(goal: float, seconds: float) -> bool:
    """Moves the view up or down to this pitch, slow at both ends like a hand. Left and right
    stays with the player."""
    step, start = _look_step, _pitch
    if not step:
        return False
    begun, sent = _clock(), 0
    total = round((goal - start) / step)
    while True:
        if not _in_game:            # a menu opened: the mouse belongs to the player
            return False
        part = min(1.0, (_clock() - begun) / seconds) if seconds > 0 else 1.0
        want = round(total * part * part * (3 - 2 * part))
        if want != sent:
            user32.mouse_event(0x0001, 0, want - sent, 0, 0)
            sent = want
        if part >= 1.0:
            break
        time.sleep(random.uniform(0.003, 0.007))
    # The mouse settings of Windows or the player's own hand can shift it: put that right.
    for _ in range(4):
        if _wait_for(lambda: abs(_pitch - goal) <= max(1.0, 1.5 * abs(step)), 0.075):
            return True
        if not _in_game:
            return False
        # How far did it really go? The next correction uses that.
        went = (_pitch - start) / (total * step) if total else 1.0
        if 0.3 < went < 3.0 and abs(_pitch) < 89.9:
            step *= went
        start, total = _pitch, round((goal - _pitch) / step)
        user32.mouse_event(0x0001, 0, total, 0, 0)
    return False

def _pots_needed() -> int:
    """Potions for one key press. A strong one heals 8, and more than full is wasted."""
    if not settings.throw_all_enabled or _pots_wanted:
        return 1
    return max(1, math.ceil((FULL_HEALTH - _health) / 8.0))

def _do_pots() -> None:
    """Healing potions in the order of the slots, thrown where the player looks."""
    global _pots_wanted, _pots_busy, _potted_slot
    back = _held_slot if settings.throw_all_enabled and _held_slot != _pot_slot else 0
    slot = 0
    try:
        while _pots_wanted > 0 and settings.enabled and _in_game:
            _pots_wanted -= 1
            begun = _clock()
            _wait_for(lambda: not _swap_active, THROW_STEP_MAX)     # the axe is just coming back
            slot, count = _pot_slot, _pots_in_hand
            if not slot:
                log.info("POTION none left in the hotbar")
                break
            # Blocking or eating holds the same mouse button: then only take the potion.
            busy_hand = _using_item or user32.GetAsyncKeyState(VK_RBUTTON) & 0x8000
            if busy_hand and back:
                log.info("POTION not thrown, right mouse button is in use")
                slot = 0
                break
            _potted_slot = slot
            if _held_slot != slot:
                _tap(0x30 + slot)
            if busy_hand:
                log.info("POTION slot %d taken, right mouse button is in use", slot)
                continue
            # The game reads the slot keys before the mouse, so both fit in one tick.
            user32.mouse_event(0x0008, 0, 0, 0, 0)
            done = _wait_for(lambda: _pots_in_hand < count or not _in_game, THROW_STEP_MAX)
            user32.mouse_event(0x0010, 0, 0, 0, 0)
            log.info("POTION slot %d %s after %d ms, looking %.0f degrees down, health %.0f, %d left", slot,
                     "thrown" if done else "NOT thrown", (_clock() - begun) * 1000, _pitch, _health, _pots_in_hand)
        if back and slot and _in_game:
            _tap(0x30 + back)
            _back_to(back, slot)
    finally:
        _pots_wanted, _pots_busy = 0, False

class _AimAxis:
    """One direction of the aim assist, sideways or up and down."""
    def __init__(self):
        self.seen, self.at, self.sent, self.hand = None, 0.0, [], 0.0
        self.speed, self.rest, self.mood, self.moved = 0.0, 0.0, 1.0, 0.0
        self.his, self.his_at = 0.0, None       # how fast he runs around us, and where he was

    def follow(self, at: "float | None", dt: float) -> None:
        """at = the direction he is in, None = nobody or someone else than before."""
        if at is None or self.his_at is None or dt <= 0 or abs(at - self.his_at) > 30:
            self.his = 0.0
        else:
            self.his += ((at - self.his_at) / dt - self.his) * (1 - math.exp(-dt / 0.07))
        self.his_at = at

    def watch(self, angle: float, now: float) -> None:
        """How fast the player turns by themself: what we saw without what we did."""
        dt = now - self.at
        turned = 0.0 if self.seen is None else angle - self.seen
        ours = sum(d for t, d in self.sent if now - t >= 0.008)     # younger ones are not visible yet
        self.sent = [(t, d) for t, d in self.sent if now - t < 0.008]
        self.seen, self.at = angle, now
        if not 0.0 < dt < 0.1 or abs(turned) > 60:      # a break or a teleport
            self.hand = self.speed = 0.0
            return
        self.hand += ((turned - ours) / dt - self.hand) * (1 - math.exp(-dt / 0.06))
        if abs(self.hand) > AIM_HAND:
            self.moved = now

    def step(self, off: float, half: float, now: float, dt: float, on: bool) -> int:
        """Whole mouse steps towards him. off = how far he is, half = half as wide as he is."""
        want, outside = 0.0, abs(off) - 0.6 * half
        room = settings.aim_angle - (abs(off) - half)
        if on and room > 0:
            power = settings.aim_strength / 100.0
            if outside > 0:                             # on him: where to aim is the player's choice
                want = math.copysign(11.0 * power * outside, off)
            if outside < 0 or self.his * off > 0:       # goes along with him, never past him
                want += power * self.his
            most = 200.0 * power
            want = max(-most, min(most, want)) * min(1.0, room / (0.3 * settings.aim_angle)) * self.mood
            if self.hand * want < 0:                    # the player pulls the other way: let go
                want *= max(0.0, 1.0 - abs(self.hand) / 50.0)
        # No sudden start or stop, and never quite the same speed.
        self.mood  += (1.0 - self.mood) * dt * 2.0 + 0.45 * math.sqrt(dt) * random.gauss(0.0, 1.0)
        self.mood   = max(0.6, min(1.4, self.mood))
        self.speed += (want - self.speed) * (1 - math.exp(-dt / 0.05))
        if not on and abs(self.speed) < 1.0:
            self.speed = self.rest = 0.0
        size = abs(_look_step)
        self.rest += self.speed * dt / size
        steps = int(self.rest)
        self.rest -= steps
        if steps:
            self.sent.append((now, steps * size))
        return steps

_aim_side, _aim_down = _AimAxis(), _AimAxis()
_aim_player, _aim_helped, _aim_seen = 0, 0.0, 0.0       # who, and for the log: degrees and seconds

_near = (0.0, 0.0, 0.0, 0.0)        # the closest player: when, blocks, degrees beside him, degrees above or below

def _near_one(players: str, now: float) -> None:
    global _near
    best = None
    for text in filter(None, players.split(";")):
        player, side, wide, down, high, far = map(float, text.split(":"))
        if (best is None or far < best[1]) and not (settings.friends_enabled and int(player) in _friends):
            best = now, far, max(0.0, abs(side) - wide), max(0.0, abs(down) - high)
    if best:
        _near = best

def _aim(parts: "list[str]") -> None:
    """Called for every frame of the game that has players close by."""
    global _aim_player, _aim_helped, _aim_seen
    now = _clock()
    dt  = min(0.05, now - _aim_side.at)
    _aim_side.watch(float(parts[2]), now)
    _aim_down.watch(float(parts[3]), now)
    _near_one(parts[4], now)
    if not settings.aim_enabled or not _look_step:
        return
    best = None
    for text in filter(None, parts[4].split(";")):
        player, *numbers = text.split(":")
        player = int(player)
        side, wide, down, high, far = map(float, numbers)
        if far > AIM_REACH or (settings.friends_enabled and player in _friends):
            continue
        rank = abs(side) - wide - (10.0 if player == _aim_player else 0.0)      # stays with the same one
        if abs(down) < high + 35 and (best is None or rank < best[0]):
            best = rank, player, side, wide, down, high
    fighting = _active or now - _released_at < AIM_FIGHT
    on = bool(best and settings.enabled and _in_game and fighting and not (_swap_active and not _maced or _refill_active)
              and now - max(_aim_side.moved, _aim_down.moved) < AIM_HAND_HOLD)
    same = best and best[1] == _aim_player
    if best and not same:
        _aim_player = best[1]
        _aim_side.follow(None, dt)
        _aim_down.follow(None, dt)
    _aim_side.follow(best and _aim_side.seen + best[2], dt)
    _aim_down.follow(best and _aim_down.seen + best[4], dt)
    _, _, side, wide, down, high = best or (0, 0, 0.0, 1.0, 0.0, 1.0)
    x = _aim_side.step(side, wide, now, dt, on)
    y = _aim_down.step(down, high, now, dt, on and settings.aim_vertical_enabled)
    if (x or y) and _in_game and not (_swap_active and not _maced or _refill_active):
        user32.mouse_event(0x0001, x, y if _look_step > 0 else -y, 0, 0)
    if fighting and best:
        _aim_seen += dt
        _aim_helped += abs(x) * abs(_look_step)
        if _aim_seen > 10.0:
            log.debug("AIM helped %.0f degrees in 10 s", _aim_helped)
            _aim_helped = _aim_seen = 0.0

def _do_throw() -> None:
    """Potion in hand, look down, throw, weapon in hand and look back. One potion per key press."""
    global _swap_active, _throwing, _pots_wanted
    begun = _clock()
    # The axe or the mace is just going back: that takes a moment.
    _wait_for(lambda: not _swap_active, THROW_STEP_MAX)
    _swap_active = True
    back, pitch, thrown, why = _held_slot, _pitch, 0, "done"
    health, moved, slot, first = _health, False, 0, 0.0
    look = lambda: max(0.01, random.gauss(1.0, 0.15) * settings.throw_turn_ms / 1000.0)
    goal = random.uniform(settings.throw_angle_low, settings.throw_angle_high)
    try:
        while settings.enabled and _pots_wanted > 0:
            _pots_wanted -= 1
            slot, count = _pot_slot, _pots_in_hand
            if not slot:
                break
            if _held_slot != slot:
                _tap(0x30 + slot)
            if not moved and _pitch < goal:         # else we already look down far enough
                moved = True
                if not _look_to(goal, look()):
                    why = "could not look down"
                    break
            # The game reads the slot keys before the mouse, so both fit in one tick.
            user32.mouse_event(0x0008, 0, 0, 0, 0)
            done = _wait_for(lambda: _pots_in_hand < count or not _in_game, THROW_STEP_MAX)
            user32.mouse_event(0x0010, 0, 0, 0, 0)
            if not done or not _in_game:
                why = "the game didn't throw it"
                break
            thrown += 1
            first = first or _clock() - begun
    finally:
        _pots_wanted, _throwing = 0, False
        if _in_game:
            if back and _held_slot != back:
                _tap(0x30 + back)
            if moved:
                _look_to(pitch, look())
            if back and _held_slot != back and _in_game:
                _back_to(back, slot)
        _swap_active = False
    log.info("THROW %d potions in %d ms, first after %d ms (%s), %.0f degrees down, health %.0f, speed %d, "
             "%d left in the hotbar", thrown, (_clock() - begun) * 1000, first * 1000, why, goal if moved else pitch,
             health, max(_speed, 0), _pots_in_hand)

def _do_refill() -> None:
    """Healing potions from the inventory into the free hotbar slots."""
    global _refill_active
    started, opened, moved, why = _clock(), False, 0, "done"
    pause = lambda: time.sleep(max(0.01, random.gauss(1.0, 0.25) * settings.refill_delay_ms / 1000.0))
    try:
        if not _inventory(started):
            with _lock:
                stored, free = _potions_stored, _slots_free
            if stored < 0:
                log.warning("REFILL needs mod 1.6.0 or newer")
                return
            if not stored or not free:
                log.info("REFILL nothing to do: %d healing potions in the inventory, %d free slots",
                         stored, free)
                return
            _tap(VK_E)
            opened = True
            if not _wait_for(lambda: _inventory(_clock()), REFILL_OPEN_MAX):
                why = "the inventory didn't open with E"
                return
        while settings.enabled:
            if opened and not moved:
                time.sleep(random.uniform(*REFILL_FIRST))
            pause()
            inv = _inventory(_clock())
            if not inv:
                why = "the inventory was closed"
                break
            _, free, potions = inv
            if not free or not potions:
                break
            if not _move_potion(*potions[0], free[0]):
                why = "the game didn't react"
                break
            moved += 1
        log.info("REFILL %d potions in %d ms (%s)", moved, (_clock() - started) * 1000, why)
    finally:
        if opened and _inventory(_clock()):
            _tap(VK_E)
        elif opened and not moved and why != "done":
            log.warning("REFILL stopped: %s", why)
        _refill_active = False

# ---------------------------------------------------------------------------
# Shared state
# ---------------------------------------------------------------------------
_lock = threading.Lock()

_has_target:     bool  = False
_phase:     int   = 0
_counter_active: bool  = False
_cooldown:       float = 0.0
_airborne_ms:    int   = 0
_is_knockback:   bool  = False
_hit_taken:      bool  = False
_in_game:        bool  = False   # game window focused and no menu/chat open
_ping:           int   = -1
_sprinting:      bool  = False   # the server thinks we sprint: no crit possible
_last_packet:    float = 0.0

_shield_up:      bool  = False   # he blocks our side with a shield
_axe_slot:       int   = 0       # hotbar slot (1-9) with something that disables shields, 0 = none
_held_slot:      int   = 0
_using_item:     bool  = False   # we block, eat or draw a bow: the game ignores every click
_blocking:       bool  = False   # it is a shield (mod 1.10.0)
_pitch:          float = 0.0     # where we look, 90 = straight down (from here on mod 1.11.0)
_pot_slot:       int   = 0       # first hotbar slot with a healing potion, 0 = none
_throwing:       bool  = False   # looking down for a potion: more presses mean more potions
_maced:          bool  = False   # _swap_active because of the mace: only the clicks have to wait
_mace_slot:      int   = 0       # hotbar slot of a mace that beats the held weapon right now (mod 1.14.0)
_pots_wanted:    int   = 0       # presses of the potion key that wait for their throw
_pots_busy:      bool  = False
_potted_slot:    int   = 0       # the slot we threw from: empty now, so nothing to hit with
_pots_in_hand:   int   = 0       # healing potions in the hotbar
_look_step:      float = 0.0     # degrees per step of the mouse, 0 = the mod is too old
_health:         float = 0.0
_speed:          int   = -1      # level of the Speed effect, -1 = unknown
_released_at:    float = 0.0     # when the Triggerbot key was let go

_can_lift:       bool  = False   # on the ground, and being knocked up would allow a crit
_last_hurt:      float = 0.0     # when a player last hit us
_hurt_by_shot:   bool  = False   # ...with an arrow or something thrown (mod 1.13.0)
_last_attack:    float = 0.0     # when we last hit a player
_attacks:        int   = 0
_attack_n:       str   = ""      # the number of that hit
_answered:       bool  = True    # the server has told us whether it did damage
_last_damage:    float = 0.0     # when we made the last hit that did damage

_axed_at:        float = 0.0     # the last hit on a shield with the axe
_axed_player:    int   = 0
_shield_since:   float = 0.0     # when he raised it, 0 = not up. Only for the log.
_shield_player:  int   = 0

_tick_at:        float = 0.0     # a recent game tick, and how many in a row fitted
_tick_fit:       int   = 0
_frame:          float = 0.008   # seconds per frame of the game

_active:         bool  = False
_space_held:     bool  = False   # space held down by the player (not by this app)
_swap_pending:   bool  = False
_swap_active:    bool  = False
_swap_cooldown:  float = 0.0

_refill_active:  bool  = False
_binding:        str   = ""      # the window is waiting for a new key for this setting
_mouse_bind:     int   = 0       # ...and got this mouse button
_potions_stored: int   = -1      # -1 = the mod is too old to tell
_slots_free:     int   = 0
_inv:            tuple = (-1, [], [])
_inv_time:       float = 0.0     # when the mod last said the inventory is open

# Friends: numbers the mod makes from the player's id. Only kept until the app closes, and
# never written to the log or a file.
_friends:        frozenset = frozenset()
_aimed_player:   int   = 0       # the player in the crosshair, 0 = none
_friend_aimed:   bool  = False   # ...is a friend: no click at all

def _beep(*tones: int) -> None:
    def play():
        for tone in tones:
            winsound.Beep(tone, 90)
    threading.Thread(target=play, daemon=True).start()

def _set_friends(friends) -> None:
    global _friends, _friend_aimed, _has_target, _shield_up
    with _lock:
        _friends = frozenset(friends)
        _friend_aimed = settings.friends_enabled and _aimed_player in _friends
        if _friend_aimed:
            _has_target = _shield_up = False

def _toggle_friend() -> None:
    """The player in the crosshair becomes a friend, or isn't one any more."""
    who = _aimed_player
    if not who:
        return
    _set_friends(_friends ^ {who})
    _beep(*((700, 1050) if who in _friends else (1050, 700)))

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
log_queue: "queue.Queue[str]" = queue.Queue()

class QueueHandler(logging.Handler):
    def emit(self, record):
        try:
            log_queue.put_nowait(self.format(record))
        except Exception:
            pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[QueueHandler()] + ([logging.StreamHandler()] if sys.stderr else []),
)
for _h in logging.getLogger().handlers:
    _h.setLevel(logging.INFO)

# log.info goes to the window and the file, log.debug only to the file.
log = logging.getLogger("app")
log.setLevel(logging.DEBUG)

# One file per session, next to the exe. Only times and numbers go in here.
LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(
    sys.executable if getattr(sys, "frozen", False) else __file__)), "logs")

def _open_session_log() -> None:
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        path = os.path.join(LOG_DIR, time.strftime("session-%Y-%m-%d_%H-%M-%S.txt"))
        handler = logging.FileHandler(path, encoding="utf-8")
    except OSError as exc:
        log.warning("Can't save a log file: %s", exc)
        return
    handler.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d %(message)s", "%H:%M:%S"))
    log.addHandler(handler)
    log.debug("%s %s. Only times and numbers: no names, chat, server or "
              "coordinates.", APP_NAME, APP_VERSION)
    log.info("Saving this session to %s", os.path.basename(path))

def _detail(msg: str, *args) -> None:
    """Always in the file, in the window only with "Verbose log" on."""
    log.log(logging.INFO if settings.miss_log else logging.DEBUG, msg, *args)

# ---------------------------------------------------------------------------
# Input polling (GetAsyncKeyState — no hooks, no third-party packages)
# ---------------------------------------------------------------------------
_app_pressing_space: bool = False

def _space(down: bool) -> None:
    global _app_pressing_space
    _app_pressing_space = down
    user32.keybd_event(0x20, 0, 0 if down else 0x0002, 0)

def _stop_key(down: bool) -> None:
    user32.keybd_event(VK_S, 0, 0 if down else 0x0002, 0)

def _input_poller() -> None:
    global _active, _swap_cooldown, _space_held, _refill_active, _mouse_bind, _released_at, _swap_active
    global _pots_wanted, _pots_busy, _throwing
    held = dict.fromkeys(ALL_KEYS, False)
    mouse = {}
    prev_sp = False
    while True:
        time.sleep(0.001)
        for vk in (VK_MBUTTON, VK_XBUTTON1, VK_XBUTTON2):
            down = bool(user32.GetAsyncKeyState(vk) & 0x8000)
            if down and not mouse.get(vk) and _binding:
                _mouse_bind = vk
            mouse[vk] = down

        before = dict(held)
        for name in ALL_KEYS:
            vk = getattr(settings, name)
            held[name] = bool(vk and user32.GetAsyncKeyState(vk) & 0x8000) and not _binding
        pressed = lambda name: held[name] and not before[name]

        if held["trigger_key"] != before["trigger_key"]:
            with _lock:
                _active = held["trigger_key"]
                if not _active:
                    _released_at = _clock()
            log.debug("BUTTON %s ping=%d", "down" if _active else "up", _ping)
        if pressed("swap_key") and settings.swap_enabled:
            now = _clock()
            if (now - _swap_cooldown >= settings.swap_cooldown_ms / 1000.0
                    and not _swap_active and not _refill_active):
                _swap_cooldown = now
                threading.Thread(target=_do_swap, daemon=True).start()
        if (pressed("refill_key") and settings.enabled and settings.refill_enabled
                and not (_refill_active or _swap_active)):
            now = _clock()
            if (_in_game and now - _last_packet < STALE_AFTER) or _inventory(now):
                _refill_active = True
                threading.Thread(target=_do_refill, daemon=True).start()
        if (pressed("throw_key") and settings.enabled and settings.throw_enabled and _in_game
                and _clock() - _last_packet < STALE_AFTER and not _refill_active
                and not (settings.throw_auto_enabled and _using_item)):
            if not _look_step:
                log.warning("THROW needs mod 1.11.0 or newer")
            elif not _pot_slot:
                log.info("THROW no healing potion in the hotbar")
            elif not settings.throw_auto_enabled:
                _pots_wanted = min(_pots_wanted + _pots_needed(), _pots_in_hand)
                if not _pots_busy:
                    _pots_busy = True
                    threading.Thread(target=_do_pots, daemon=True).start()
            elif _throwing:
                _pots_wanted = min(_pots_wanted + 1, _pots_in_hand)
            else:
                _throwing, _pots_wanted = True, min(_pots_needed(), _pots_in_hand)
                threading.Thread(target=_do_throw, daemon=True).start()
        if (pressed("friend_key") and settings.friends_enabled and _in_game
                and _clock() - _last_packet < STALE_AFTER):
            _toggle_friend()
        for name, switch in SWITCH_KEYS.items():
            # Only while playing, so that typing in the chat never switches anything.
            if pressed(name) and _in_game and _clock() - _last_packet < STALE_AFTER:
                setattr(settings, switch, not getattr(settings, switch))
                log.info("KEY %s %s", switch.replace("_enabled", "").replace("_", " "),
                         "on" if getattr(settings, switch) else "off")
        sp = bool(user32.GetAsyncKeyState(VK_SPACE) & 0x8000) and not _app_pressing_space
        if sp and not prev_sp:
            with _lock:
                _space_held = True
        elif not sp and prev_sp:
            with _lock:
                _space_held = False
        prev_sp = sp

threading.Thread(target=_input_poller, daemon=True).start()

# ---------------------------------------------------------------------------
# UDP reader thread
# ---------------------------------------------------------------------------
def _yes(value: str) -> str:
    return "yes" if value == "1" else "no"

def _log_event(parts: "list[str]") -> None:
    """What the server says about a hit. For the log; pselect also uses when he hit us."""
    global _hurt_by_shot, _last_hurt, _last_attack, _attacks, _inv, _inv_time, _attack_n, _answered, _last_damage
    kind = parts[1]
    if kind == "ATTACK":
        n, player, charge, crit, ground, fall, sprint, dist, ticks = parts[2:11]
        if player == "1":
            with _lock:
                _last_attack = _clock()
                _attacks    += 1
                _attack_n, _answered = n, False
        log.debug("ATTACK #%s on=%s cd=%s crit-expected=%s ground=%s fall=%s sprint=%s "
                  "dist=%s weapon=%s ping=%d", n, "player" if player == "1" else "mob",
                  charge, _yes(crit), _yes(ground), fall, _yes(sprint), dist, ticks, _ping)
    elif kind == "RESULT":
        n, hit, crit, after = parts[2:6]
        with _lock:
            if n == _attack_n and not _answered:
                _answered = True
                if hit == "1":
                    _last_damage = _last_attack
        if hit == "1":
            _detail("RESULT #%s %s after=%sms", n, "CRIT" if crit == "1" else "hit", after)
        else:
            _detail("RESULT #%s NO DAMAGE", n)
    elif kind == "HURT":
        if parts[2] == "1":
            with _lock:
                _last_hurt    = _clock()
                _hurt_by_shot = len(parts) > 4 and parts[4] == "1"
        log.debug("HURT by=%s attacker-falling=%s ping=%d%s", "player" if parts[2] == "1" else "other",
                  _yes(parts[3]), _ping, " shot" if len(parts) > 4 and parts[4] == "1" else "")
    elif kind == "INV":
        potions = []
        for potion in filter(None, parts[5].split(";")):
            slot, x, y = potion.split(":")
            potions.append((int(slot), float(x), float(y)))
        with _lock:
            _inv = int(parts[3]), [int(c) for c in parts[4]], potions
            _inv_time = _clock() if parts[2] == "1" else 0.0     # 0 = another window is in front
    elif kind == "HURTCRIT":
        log.debug("HURT was a crit")

def _saw_tick(now: float) -> None:
    """The charge changed, so the game has just done a tick."""
    global _tick_at, _tick_fit
    steps = round((now - _tick_at) / TICK)
    error = now - _tick_at - steps * TICK
    if abs(error) > TICK_SLACK or steps > TICK_TRUST / TICK:
        # One late frame doesn't move the ticks. Start over only when it keeps happening.
        _tick_fit -= 2
        if _tick_fit <= 0 or steps > TICK_TRUST / TICK:
            _tick_at, _tick_fit = now, 0
    elif steps > 0:
        _tick_at += steps * TICK + 0.3 * error
        _tick_fit = min(_tick_fit + 1, TICK_FITS)

def _till_tick(now: float) -> float:
    """Seconds until the game handles the next click. 0 = not known, just click."""
    if _tick_fit < TICK_FITS or now - _tick_at > TICK_TRUST:
        return 0.0
    return TICK - (now - _tick_at) % TICK

def _udp_reader(sock: socket.socket) -> None:
    global _has_target, _phase, _counter_active, _cooldown
    global _airborne_ms, _is_knockback, _hit_taken, _in_game, _ping, _sprinting, _can_lift
    global _last_packet, _frame, _potions_stored, _slots_free, _shield_up, _axe_slot, _held_slot
    global _using_item, _aimed_player, _friend_aimed, _blocking
    global _pitch, _pot_slot, _pots_in_hand, _look_step, _health, _speed, _mace_slot
    sock.setblocking(True)
    sock.settimeout(1.0)
    warned_old_mod = False
    prev_state = None
    prev_armor = None
    near_at, frames, longest, frames_at = 0.0, 0, 0.0, 0.0
    while True:
        try:
            data, _ = sock.recvfrom(512)
            parts = data.decode().strip().split(",")
            if parts[0] == "E" and parts[1] == "AIM":
                _aim(parts)
            elif parts[0] == "E":
                _log_event(parts)
            elif len(parts) >= 4:
                with _lock:
                    now = _clock()
                    if float(parts[3]) != _cooldown:
                        _saw_tick(now)
                    gap = now - _last_packet
                    _frame += 0.05 * (min(gap, TICK) - _frame)
                    _aimed_player   = int(parts[18]) if len(parts) > 18 else 0
                    _friend_aimed   = settings.friends_enabled and _aimed_player in _friends
                    _has_target     = parts[0] == "1" and not _friend_aimed
                    _phase     = int(parts[1])
                    _counter_active = parts[2] == "1"
                    _cooldown       = float(parts[3])
                    _airborne_ms    = int(parts[4]) if len(parts) > 4 else 9999
                    _is_knockback   = parts[5] == "1" if len(parts) > 5 else False
                    _hit_taken      = parts[6] == "1" if len(parts) > 6 else False
                    _in_game        = parts[7] == "1" if len(parts) > 7 else False
                    _ping           = int(parts[8]) if len(parts) > 8 else -1
                    _sprinting      = parts[9] == "1" if len(parts) > 9 else False
                    _can_lift       = parts[10] == "1" if len(parts) > 10 else False
                    _potions_stored = int(parts[12]) if len(parts) > 13 else -1
                    _slots_free     = int(parts[13]) if len(parts) > 13 else 0
                    _shield_up      = len(parts) > 16 and parts[14] == "1" and not _friend_aimed
                    _axe_slot       = int(parts[15]) if len(parts) > 16 else 0
                    _held_slot      = int(parts[16]) if len(parts) > 16 else 0
                    _using_item     = len(parts) > 17 and parts[17] == "1"
                    _blocking       = len(parts) > 19 and parts[19] == "1"
                    if len(parts) > 25:
                        _pitch, _pot_slot, _pots_in_hand = float(parts[20]), int(parts[21]), int(parts[22])
                        _look_step, health, speed = float(parts[23]), float(parts[24]), int(parts[25])
                        if health <= 0.0 < _health:
                            log.debug("DIED")
                        if speed != _speed:
                            log.debug("SPEED %d", speed)
                        _health, _speed = health, speed
                    _mace_slot      = int(parts[26 if settings.mace_all_servers else 27]) if len(parts) > 27 else 0
                    _last_packet    = now
                _watch_shield(now)
                if len(parts) > 11 and parts[11] != prev_armor:
                    prev_armor = parts[11]
                    log.debug("ARMOR knockback resistance %s%%", prev_armor)
                # While the button is held: every change, so a fight can be replayed.
                state = (_has_target, _phase, _counter_active, _cooldown >= 0.99,
                         _is_knockback, _hit_taken, _in_game, _sprinting)
                noted = _active or now - _released_at < 3.0
                if noted and state != prev_state:
                    log.debug("STATE phase=%d target=%d cd=%.2f air=%d counter=%d kb=%d "
                              "hurt=%d ingame=%d sprint=%d use=%d", _phase, _has_target, _cooldown,
                              _airborne_ms, _counter_active, _is_knockback, _hit_taken, _in_game,
                              _sprinting, _using_item)
                prev_state = state if noted else None
                # Charged and he is close, but the game says he can't be hit: why?
                if (_active and _in_game and not _has_target and not _friend_aimed and _cooldown >= 0.99
                        and now - near_at > 0.25 and now - _near[0] < 0.1 and _near[1] < 4.5):
                    near_at = now
                    log.debug("CAN'T HIT he is %.1f blocks away, %.0f degrees beside him, %.0f above or below", *_near[1:])
                if _in_game and noted:
                    frames, longest = frames + 1, max(longest, gap)
                    if now - frames_at > 10.0:
                        if now - frames_at < 12.0:
                            log.debug("GAME %.0f messages a second (one per frame, at most about 200), longest "
                                      "freeze %.0f ms", frames / (now - frames_at), longest * 1000)
                        frames, longest, frames_at = 0, 0.0, now
                if len(parts) < 12 and not warned_old_mod:
                    warned_old_mod = True
                    log.warning("Old mod version detected: install 1.5.1 or newer, "
                                "otherwise priority select does nothing")
        except socket.timeout:
            pass
        except Exception as exc:
            if sock.fileno() == -1:     # closed: the app is shutting down
                return
            log.warning("UDP read error: %s", exc)

# ---------------------------------------------------------------------------
# Main worker loop
# ---------------------------------------------------------------------------
def _pselect_limit(hurt_ago: float) -> float:
    """How long to wait for his hit, in seconds. 0 = don't wait."""
    if hurt_ago >= TRADE_WINDOW:
        return max(PSELECT_STAB_MS / 1000.0, settings.pselect_normal_ms / 1000.0)
    # Trading: only wait when his sword is about to be ready again.
    limit = settings.pselect_chain_ms / 1000.0
    return limit if SWORD_CYCLE - hurt_ago <= limit else 0.0

def _worker_loop(stop_flag: threading.Event) -> None:
    global _swap_active, _swap_cooldown, _potted_slot, _maced
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind(("127.0.0.1", UDP_PORT))
    except OSError as e:
        log.error("Bind failed: %s - is another instance running?", e)
        return

    threading.Thread(target=_udp_reader, args=(sock,), daemon=True).start()
    log.info("Listening on UDP :%d", UDP_PORT)

    next_attack      = 0.0

    # Priority select
    wait_since       = 0.0      # 0 = not waiting
    wait_limit       = 0.0
    last_aim         = 0.0
    selected         = False    # he hit us while our sword was ready: the next crit is ours
    lifted           = False    # ...and we have been in the air since
    gave_up_at       = 0.0      # last wait that ended without his hit

    click_time       = 0.0
    watching_recover = False
    awaiting_reset   = False
    cycle_samples: list[float] = []
    debounce         = DEBOUNCE_FALLBACK

    # Human timing: nothing is hit before these
    aim_due = ready_due = fall_due = 0.0
    seen_at          = 0.0
    was_charged      = False
    was_falling      = False
    early            = False    # this hit may come one tick before the full charge

    # Clicking just before the game tick
    tick_margin      = TICK_MARGIN
    expected         = 0.0      # the tick that should handle the last click

    # Misses on purpose
    seen_attacks     = 0
    miss_debt        = random.random()

    seen_hurt        = 0.0
    jump_due         = 0.0      # when to press space for the jump reset, 0 = not
    jump_ready       = 0.0      # no jump reset before this
    stop_since       = 0.0      # holding S since, 0 = not
    stop_ready       = 0.0
    stop_from        = random.uniform(*STOP_FROM_MS)
    stop_attacks     = 0
    stop_until       = 0.0      # after the hit: when to let go of S
    space_up_at      = 0.0      # when to let go of the space press below
    air_hold_since   = 0.0      # when we started holding an air click for crit

    # Only for the log: how long the sword was ready before the hit, and for how
    # much of that nothing was in the crosshair.
    ready_since      = 0.0
    no_aim           = 0.0
    prev_now         = _clock()

    try:
        while not stop_flag.is_set():
            time.sleep(LOOP_SLEEP)
            now = _clock()
            dt, prev_now = now - prev_now, now

            with _lock:
                active         = _active
                has_target     = _has_target
                phase     = _phase
                counter_active = _counter_active
                cooldown       = _cooldown
                airborne_ms    = _airborne_ms
                can_lift       = _can_lift
                last_hurt      = _last_hurt
                by_shot        = _hurt_by_shot
                space_held     = _space_held
                last_attack    = _last_attack
                attacks        = _attacks
                sprinting      = _sprinting
                till_tick      = _till_tick(now)
                frame          = _frame
                using_item     = _using_item
                friend_aimed   = _friend_aimed
                blocked        = _shield_up and _axe_slot and _held_slot
                shield_up      = blocked and _axe_ready(now)
                can_act        = (settings.enabled and _in_game and not _refill_active
                                  and now - _last_packet < STALE_AFTER)

            if space_up_at and now >= space_up_at:
                space_up_at = 0.0
                if not space_held:      # the player took over: their own release counts
                    _space(False)

            if stop_since and attacks != stop_attacks and not stop_until:
                stop_until = now + random.uniform(*STOP_RELEASE)
            if stop_since and (not can_act or not active or 0.0 < stop_until <= now
                               or airborne_ms == 0 or now - stop_since > STOP_MAX):
                _stop_key(False)
                stop_since = stop_until = 0.0
                stop_ready = now + STOP_MAX
                stop_from  = random.uniform(*STOP_FROM_MS)

            if _swap_active and not _maced:
                continue

            # Master switch off, menu/chat open, another window in front, or no
            # fresh data from the mod: never click or press anything.
            if not can_act:
                watching_recover = False
                seen_hurt        = last_hurt
                jump_due         = 0.0
                wait_since       = 0.0
                selected         = lifted = False
                ready_since      = 0.0
                continue

            # --- AUTO JUMP RESET ---
            # Starts at the damage event. The health only drops 20 to 50 ms later, and by then
            # his knockback has often lifted us already. Not in the air, and not while the
            # player holds space: the game jumps by itself then, and letting go of space here
            # would cancel their jump.
            if last_hurt != seen_hurt:
                seen_hurt = last_hurt
                if (settings.jump_reset_enabled and not (by_shot and settings.jump_skip_shots) and now - last_hurt < HURT_FRESH
                        and airborne_ms == 0 and now >= jump_ready):
                    if random.random() * 100 < settings.jump_chance_pct:
                        jump_due = now + _gauss_jitter(settings.jump_accuracy_ms)
                    else:
                        _detail("JUMP-RESET skipped (chance roll)")
            if jump_due and now >= jump_due:
                jump_due = 0.0
                if airborne_ms == 0 and not space_held and not space_up_at:
                    _space(True)
                    space_up_at = now + random.uniform(*SPACE_HOLD)
                    jump_ready  = now + settings.jump_cooldown_ms / 1000.0
                    _detail("JUMP-RESET (hit taken %dms ago)", (now - last_hurt) * 1000)

            if _swap_active:        # the mace is in the hand: no second hit with it
                continue

            # --- SPRINT STOP ---
            if (settings.stop_sprint_enabled and active and sprinting and not stop_since
                    and not using_item
                    and now >= stop_ready and stop_from <= airborne_ms < STOP_UNTIL_MS
                    and cooldown >= STOP_CHARGE and now - last_aim < STOP_AIM):
                stop_since   = now
                stop_attacks = attacks
                _stop_key(True)
                log.debug("SPRINT-STOP air=%dms cd=%.2f", airborne_ms, cooldown)

            if attacks != seen_attacks:
                # Spread out evenly, not rolled for every hit: no long runs without a miss.
                miss_debt    = min(MISS_DEBT_MAX, miss_debt + (attacks - seen_attacks)
                                   * settings.miss_per_100 / 100.0 * random.uniform(0.5, 1.5))
                seen_attacks = attacks
                if expected and 0.5 * TICK < last_attack - expected < 1.5 * TICK:
                    tick_margin = min(TICK_MARGIN_MAX, tick_margin + 0.003)
                    log.debug("TICK missed by one, now clicking %.0f ms earlier", tick_margin * 1000)
                elif expected:
                    tick_margin = max(TICK_MARGIN, tick_margin - 0.0002)
                expected = 0.0

            human   = settings.human_pct / 100.0
            charged = cooldown >= (EARLY_CHARGE if early else FULL_CHARGE)
            if phase == 2 and charged:
                phase = 3          # the mod only counts a full charge as ready

            # --- WAIT FOR COOLDOWN RESET ---
            if awaiting_reset and (not charged or now - click_time > RESET_TIMEOUT):
                awaiting_reset = False

            # --- ADAPTIVE DEBOUNCE ---
            if watching_recover and not awaiting_reset and charged:
                cycle = now - click_time
                if 0.25 < cycle < 2.5:
                    cycle_samples.append(cycle)
                    if len(cycle_samples) > 4:
                        cycle_samples.pop(0)
                    if len(cycle_samples) >= 2:
                        weights = list(range(1, len(cycle_samples))) + [len(cycle_samples)]
                        avg_cycle = sum(c * w for c, w in zip(cycle_samples, weights)) / sum(weights)
                    else:
                        avg_cycle = cycle_samples[0]
                    debounce = max(DEBOUNCE_MIN, min(DEBOUNCE_MAX, avg_cycle * settings.debounce_factor))
                watching_recover = False

            if not active or not charged or awaiting_reset:
                ready_since = no_aim = 0.0
            elif not ready_since:
                ready_since = now
            elif not has_target:
                no_aim += dt

            lead    = 1.5 * frame + tick_margin     # click when the next tick is this close
            in_time = not till_tick or TICK_TOO_LATE * frame <= till_tick <= lead

            def do_click(reason: str, jitter_ms: float = 0.0, override_next: float = 0.0) -> None:
                nonlocal click_time, watching_recover, awaiting_reset, next_attack, early
                nonlocal expected
                global _swap_active, _maced
                back, mace = _held_slot, _mace_slot
                if not (settings.mace_enabled and mace and back and mace != back and reason != "MISS"
                        and random.random() * 100 < settings.mace_chance_pct):
                    mace = 0
                hit = _click(jitter_ms=jitter_ms, slot=mace)
                if hit is False:
                    log.debug("CLICK-CANCELLED[%s] target gone during the jitter", reason)
                    return
                if mace:
                    _swap_active = _maced = True
                    threading.Thread(target=_mace_back, args=(back, mace, _clock()), daemon=True).start()
                took = _clock() - now        # jitter + how long the button was down
                _detail("CLICK[%s] air=%dms cd=%.2f db=%.3f waited=%dms (no target %dms) took=%dms tick=%dms",
                        reason, airborne_ms, cooldown, debounce,
                        (now - ready_since) * 1000 if ready_since else 0, no_aim * 1000,
                        took * 1000, till_tick * 1000)
                # Only when the app chose this moment. He can also come into the crosshair so
                # late that no click makes that tick.
                expected         = now + till_tick if till_tick > 0.7 * lead else 0.0
                click_time       = now
                watching_recover = True
                awaiting_reset   = True
                next_attack      = now + (override_next if override_next else debounce)
                early            = random.random() < max(RHYTHM, human * 4)

            # --- HUMAN TIMING ---
            # The cheap part comes first on the slider: an uneven rhythm and a slower first
            # reaction. Reacting again after every short slip of the aim costs the most
            # damage, so that only starts above 50%.
            too_soon = False
            if human:
                spread = 45 * human ** 0.35
                if has_target:
                    away = now - seen_at
                    if away > OUT_OF_SIGHT:
                        aim_due = now + _human_delay(180 * human, spread)
                    elif away > SLIPPED and human > 0.5:
                        again   = 2 * human - 1
                        aim_due = now + _human_delay(70 * again, 35 * again)
                    seen_at = now
                ready = charged and not awaiting_reset
                if ready and not was_charged:
                    ready_due = now + _human_delay(90 * human, spread)
                was_charged = ready
                falling = phase == 3
                if falling and not was_falling:
                    fall_due = now + _human_delay(60 * human, 0.75 * spread)
                was_falling = falling
                too_soon = now < max(aim_due, ready_due, fall_due if falling else 0.0)

            # --- PSELECT ---
            # On the ground with a ready sword: hold the hit for a moment. If he hits first,
            # his knockback lifts us and our hit on the way down is a crit.
            hold = False
            if has_target:
                last_aim = now
            if not (settings.pselect_enabled and active and charged and not awaiting_reset):
                wait_since = 0.0
                selected   = lifted = False
            elif lifted and can_lift:
                pass        # we landed without our crit: hit back now, don't give him another hit
            elif can_lift and now - last_aim < AIM_SLIP:
                hurt_ago = now - last_hurt
                if not wait_since or not wait_limit:
                    wait_since = now
                    # He didn't hit back last time: don't wait again until he does, otherwise
                    # every hit of a combo would come late.
                    no_answer  = gave_up_at > last_hurt and now - max(click_time, gave_up_at) < NEW_FIGHT
                    wait_limit = 0.0 if no_answer else _pselect_limit(hurt_ago)
                    if wait_limit:
                        _detail("PSELECT waiting up to %dms (%s)", wait_limit * 1000,
                                "trading" if hurt_ago < TRADE_WINDOW else "normal")
                elif not selected and now - last_aim > AIM_FLICKER:
                    # He slipped out of the crosshair, which happens a lot on the ground.
                    # Don't wait again: hit him as soon as he is back.
                    wait_limit = 0.0
                    gave_up_at = now
                    _detail("PSELECT lost him after %dms, hitting as soon as he is back", (now - wait_since) * 1000)
                if hurt_ago < LIFT_GRACE and not selected:
                    selected = True
                    _detail("PSELECT he hit after %dms", (now - wait_since) * 1000)
                hold = hurt_ago < LIFT_GRACE or now - wait_since < wait_limit
            else:
                wait_since = 0.0
                lifted     = selected and not can_lift

            if _pots_busy or (_pot_slot and _held_slot == _pot_slot):       # a potion in the hand, not a weapon
                continue
            if _potted_slot:
                if _held_slot == _potted_slot:
                    continue
                _potted_slot = 0

            # We block or eat: the game would ignore the click. With a friend in the crosshair
            # not even a miss on purpose: it would hit them.
            if friend_aimed or (using_item and not (shield_up and _own_shield())):
                continue

            # --- MISS ON PURPOSE ---
            if (active and miss_debt >= 1.0 and not has_target and cooldown < 0.5
                    and MISS_FROM < now - last_attack < MISS_UNTIL and in_time):
                miss_debt -= 1.0
                do_click("MISS")
                expected = 0.0
                continue

            # --- SHIELD ---
            # Nothing else gets through a raised shield, and an axe disables it at any charge.
            # In the logs of 1.15.0 it failed 15 of 16 times within half a second of our own hit.
            if (settings.shield_swap_enabled and active and shield_up and has_target and not too_soon
                    and now - _swap_cooldown >= settings.swap_cooldown_ms / 1000.0):
                _swap_cooldown = now
                _swap_active   = True       # before the thread starts: no other click in between
                threading.Thread(target=_do_swap, args=(True,), daemon=True).start()
                continue

            # The sword does nothing to a shield and would only make the axe wait.
            if using_item or (blocked and settings.shield_swap_enabled):
                continue

            if not active or too_soon or not in_time:
                continue

            # Only with a charged sword: a weak hit does little damage and resets the cooldown.
            # Not while a crit is coming (1): that is at most 0.35 s away and worth more.
            if (counter_active and has_target and now >= next_attack
                    and charged and not awaiting_reset and phase != 1
                    and not hold and not (stop_since and sprinting)):
                do_click("COUNTER", override_next=0.20)
                continue

            if awaiting_reset or not (has_target and charged and now >= next_attack):
                continue

            if phase == 3:
                ping_off = settings.ping_ms / 2.0
                if airborne_ms + ping_off >= FALLDIR_WARMUP_MS:
                    air_hold_since = 0.0
                    do_click("PSELECT" if selected else "PINK")

            elif phase == 0 and not hold:
                gave_up = wait_since and wait_limit
                if not gave_up and airborne_ms > 0 and sprinting:
                    if not air_hold_since:
                        air_hold_since = now
                    if now - air_hold_since < 0.10:
                        continue
                    air_hold_since = 0.0
                else:
                    air_hold_since = 0.0
                do_click("PSELECT-TIMEOUT" if gave_up else "AIR" if airborne_ms > 0 else "GROUND",
                         jitter_ms=0.0 if till_tick else settings.ground_jitter_ms)
                if gave_up and click_time == now:
                    gave_up_at = now

    finally:
        if space_up_at:
            _space(False)
        if stop_since:
            _stop_key(False)
        try: sock.close()
        except Exception: pass

# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------
W, H             = 1040, 640
BG, SIDE, PANEL  = "#0f0f10", "#151517", "#131314"
ROW, ROW_ON      = "#1c1c1e", "#1d3a55"
LINE, LINE_ON    = "#29292c", "#3a6f9e"
TEXT, DIM        = "#f1f2f4", "#7d8089"
BLUE             = "#1f7fdb"
GREEN, ORANGE, RED, GREY = "#2ecc71", "#f39c12", "#e74c3c", "#6a6e78"
CORNER           = 4           # almost square, only a little soft
SEE_THROUGH      = "#010102"   # this color is invisible in the pinned list
FONT, ICONS      = "Segoe UI", "Segoe MDL2 Assets"
LIGHT            = "#8fbfed"   # the lighter end of BLUE
ACCENTS          = {"Blue": "#1f7fdb", "Cyan": "#0f9fb5", "Green": "#1f9d61", "Purple": "#7c55e0",
                    "Pink": "#d0408c", "Red": "#cf3f3f", "Orange": "#d06f1c", "Gray": "#6c7484"}
ICON             = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))),
                                "loading.ico")


class Slide:
    """One slider. zones = [(up to this value, color), ...], lowest first."""
    def __init__(self, label, name, low, high, fmt="{:.0f}", zones=None, tip="", step=1, scale=1,
                 whole=False):
        self.label, self.name, self.low, self.high, self.fmt = label, name, low, high, fmt
        self.zones, self.tip = zones or [(high, GREY)], tip
        self.step, self.scale, self.whole = step, scale, whole

    @property
    def value(self):
        return getattr(settings, self.name) * self.scale

    def pick(self, value):
        """Only matters with two handles."""

    def text(self):
        return self.fmt.format(self.value)

    def set(self, value):
        value = max(self.low, min(self.high, round(value / self.step) * self.step))
        setattr(settings, self.name, int(value) if self.whole else value / self.scale
                if self.scale != 1 else value)

    def color(self):
        return next((c for top, c in self.zones if self.value <= top + 1e-9), self.zones[-1][1])


class Range(Slide):
    """A slider with two handles. part = the setting of the handle that is being moved."""
    def __init__(self, label, name, other, *args, **more):
        super().__init__(label, name, *args, **more)
        self.other = self.part = other

    @property
    def both(self):
        return getattr(settings, self.name), getattr(settings, self.other)

    @property
    def value(self):
        return getattr(settings, self.part)

    def pick(self, value):
        """The handle closest to the mouse. If they are on top of each other, the one that can go there."""
        low, high = self.both
        self.part = self.name if abs(value - low) < abs(value - high) or low == high > value else self.other

    def set(self, value):
        value = float(max(self.low, min(self.high, round(value / self.step) * self.step)))
        low, high = self.both
        if self.part == self.name and value > high:         # pulled past the other one: now that one moves
            setattr(settings, self.name, high)
            self.part = self.other
        elif self.part == self.other and value < low:
            setattr(settings, self.other, low)
            self.part = self.name
        setattr(settings, self.part, value)

    def text(self):
        low, high = (self.fmt.format(v) for v in self.both)
        return low if low == high else f"{low.rstrip('°')} - {high}"

    def color(self):
        """The worse one of the two ends."""
        colors = [next((c for top, c in self.zones if v <= top + 1e-9), self.zones[-1][1]) for v in self.both]
        return next((c for c in (RED, ORANGE) if c in colors), colors[0])


class Module:
    """One row on a page. switch = the setting it turns on and off, inline = slider in the row."""
    def __init__(self, title, text, switch=None, sliders=(), inline=None, about="", bind=None,
                 friends=False, colors=False, toggles=(), discord=False):
        self.toggles = toggles      # more switches: (label, small text, setting)
        self.discord = discord      # shows the connection and the ID buttons
        self.friends = friends      # shows the friends count
        self.colors  = colors       # shows the colors to choose from
        self.title, self.text, self.switch, self.bind = title, text, switch, bind
        self.sliders, self.inline, self.about = sliders, inline, about


PAGES = [
    ("Combat", "\ue945", [
        Module("Triggerbot", "Hits when the crit lands", "enabled", bind="trigger_key", sliders=[
            Slide("Click hold min", "click_hold_min_ms", 1, 15, "{:.1f} ms",
                  [(6, GREEN), (10, ORANGE), (15, RED)], step=0.5,
                  tip="How long the button stays down at least. The server never sees this; long holds only slow the app down."),
            Slide("Click hold max", "click_hold_max_ms", 1, 15, "{:.1f} ms",
                  [(6, GREEN), (10, ORANGE), (15, RED)], step=0.5,
                  tip="How long the button stays down at most."),
            Slide("Ground jitter", "ground_jitter_ms", 0, 50, "{:.0f} ms",
                  [(5, ORANGE), (20, GREEN), (35, ORANGE), (50, RED)],
                  tip="Random delay on ground hits. Only used while the game's tick rhythm is not known yet."),
            Slide("Debounce", "debounce_factor", 10, 30, "{:.0f} %", [(20, GREEN), (30, ORANGE)], scale=100,
                  tip="Shortest pause after a click, as a share of the weapon's cooldown."),
        ], about="Master switch: off means the app never clicks or presses anything."),
        Module("Aim Assist", "Helps you stay on him", "aim_enabled", bind="aim_key", sliders=[
            Slide("Strength", "aim_strength", 5, 100, "{:.0f} %",
                  [(60, GREEN), (80, ORANGE), (100, RED)], step=5,
                  tip="How fast it follows him. Low feels like your own aim."),
            Slide("Angle", "aim_angle", 5, 60, "{:.0f}°", [(30, GREEN), (45, ORANGE), (60, RED)], step=5,
                  tip="Only helps when he is this close to your crosshair."),
        ], toggles=[("Up and down too", "Looks weird, sideways is enough", "aim_vertical_enabled")],
               about="Only while you fight and move the mouse yourself. It lets go when you pull away, and leaves you "
                     "alone once you are on him. Not on friends. Needs mod 1.12.0."),
        Module("Hitselect", "Waits for his hit, then crits", "pselect_enabled", bind="pselect_key", sliders=[
            Slide("Wait, normal", "pselect_normal_ms", 0, 300, "{:.0f} ms",
                  [(20, GREEN), (100, ORANGE), (300, RED)], step=5,
                  tip="In your logs, waits of 140 ms and more lost him from the crosshair on the ground."),
            Slide("Wait, trading", "pselect_chain_ms", 0, 400, "{:.0f} ms",
                  [(60, GREEN), (120, ORANGE), (400, RED)], step=5,
                  tip="The same while you are trading hits. 220 ms was far too long in your logs."),
        ], about="Only works in netherite. It cost damage in tests, so it starts off."),
        Module("Friends", "Never attacks your teammates", "friends_enabled", bind="friend_key", friends=True,
               about="Aim at a player within reach and press the key: a rising sound = friend, a falling one = not any more. "
                     "Forgotten when the app closes. Needs mod 1.9.0."),
    ]),
    ("Swaps", "\ue8ab", [
        Module("Hitswap", "Swaps, hits, swaps back", "swap_enabled", bind="swap_key", sliders=[
            Slide("Swap to slot", "swap_to_slot", 1, 9, whole=True, tip="For example your axe."),
            Slide("Main slot", "swap_main_slot", 1, 9, whole=True, tip="For example your sword."),
            Slide("Cooldown", "swap_cooldown_ms", 100, 1000, "{:.0f} ms",
                  [(200, RED), (400, ORANGE), (1000, GREEN)], step=10,
                  tip="Shortest time between two swaps, also for Shield Breaker. An estimate, not tested against an anticheat."),
            Slide("Swap back after", "swap_back_ms", 50, 200, "{:.0f} ms",
                  [(59, ORANGE), (110, GREEN), (200, ORANGE)], step=5,
                  tip="Average time on the other slot, a bit different every time. Longer means your sword charges later. An estimate, not tested against an anticheat."),
        ], about="Also works from axe to sword: set the axe as main slot. "
                 "Does nothing in menus or without a target in the crosshair."),
        Module("Shield Breaker", "Axes a raised shield by itself", "shield_swap_enabled", bind="shield_key", sliders=[
            Slide("Reaction delay", "shield_delay_ms", 0, 200, "{:.0f} ms", [(50, GREEN), (100, ORANGE), (200, RED)], step=5,
                  tip="Average wait before the axe, a bit different every time. 0 = at once. "
                      "0 and 50 ms got no warnings in bot tests on Intave and Grim."),
        ], toggles=[("Lower my shield", "Off: waits until you stop blocking", "shield_own_enabled")],
               about="Hold the Triggerbot key: when he blocks, the app hits his shield with the axe from your hotbar. "
                     "Lower my shield does it while you block too, so you are open for a moment."),
        Module("Auto Mace Hitswap", "Hits with your mace by itself", "mace_enabled", bind="mace_key", sliders=[
            Slide("Chance", "mace_chance_pct", 10, 100, "{:.0f} %", step=5,
                  tip="How many of the hits that are worth it use the mace. Lower looks less regular."),
            Slide("Swap back after", "mace_back_ms", 50, 150, "{:.0f} ms", [(54, ORANGE), (90, GREEN), (150, ORANGE)], step=5,
                  tip="Average time on the mace, a bit different every time. Longer means your sword charges later."),
        ], toggles=[("Server allows swaps", "Off: Breach only where it surely works", "mace_all_servers")],
               about="Uses the mace from your hotbar when it does more damage: smashes from a fall, and Breach against armor. "
                     "Most servers (Paper) block Breach swaps, there it only smashes. Needs mod 1.14.0."),
    ]),
    ("Movement", "\ue805", [
        Module("Sprint Stop", "Taps S in the air to allow the crit", "stop_sprint_enabled", bind="sprint_key",
               about="A sprinting player can't crit. This stops the sprint just before the hit on the way down. "
                     "Needs sprint held or on toggle."),
        Module("Jump Reset", "Jumps when he hits you", "jump_reset_enabled", bind="jump_key", sliders=[
            Slide("Chance", "jump_chance_pct", 0, 100, "{:.0f} %",
                  [(30, ORANGE), (65, GREEN), (85, ORANGE), (100, RED)],
                  tip="100 % without delay got warnings from Intave; 60 % with 20 ms got none. That was before 1.9.0 made it faster."),
            Slide("Delay max", "jump_accuracy_ms", 0, 100, "{:.0f} ms",
                  [(5, RED), (10, ORANGE), (20, GREEN), (35, ORANGE), (100, RED)],
                  tip="Random delay before the jump. Near 0 looks automatic, above 35 ms it often comes too late."),
        ], toggles=[("Skip bow hits", "No jump after arrows or thrown things", "jump_skip_shots")],
               about="Jumping at the moment of his hit means less knockback. Skip bow hits needs mod 1.13.0."),
    ]),
    ("Potions", "\ue95e", [
        Module("Potion Refill", "Fills your free hotbar slots", "refill_enabled", [
            Slide("Pause per potion", "refill_delay_ms", 20, 200, "{:.0f} ms",
                  [(35, RED), (55, ORANGE), (110, GREEN), (200, ORANGE)], step=5,
                  tip="Average pause before each potion, a bit different every time. An estimate, not tested against an anticheat."),
        ], bind="refill_key",
            about="Opens your inventory, puts splash healing potions into the free hotbar slots and closes it "
                  "again. You can't move or hit meanwhile. Needs mod 1.6.0 and the normal keys: E and 1-9."),
        Module("Auto Pot", "Throws a healing potion", "throw_enabled", [
            Range("Angle", "throw_angle_low", "throw_angle_high", 30, 89, "{:.0f}°", [(49, RED), (62, ORANGE), (89, GREEN)],
                  tip="Only for Look down for me: each time a random angle between the two handles. 89 is straight down. "
                      "From 65 on you get almost all of the healing, at 45 about two thirds."),
            Slide("Look time", "throw_turn_ms", 10, 200, "{:.0f} ms",
                  [(24, ORANGE), (100, GREEN), (200, ORANGE)], step=5,
                  tip="Only for Look down for me: average time to look down, and again to look back."),
        ], toggles=[
            ("Throw them for me", "One press: as many as you need to be full", "throw_all_enabled"),
            ("Look down for me", "Looks down, throws, looks back up", "throw_auto_enabled")], bind="throw_key",
            about="One press throws one healing potion where you look, the next press the next one. With Throw them for me "
                  "one press throws as many as you need, in order, then your weapon comes back."),
    ]),
    ("Human", "\ue77b", [
        Module("Human Timing", "Slower, less even hits", inline=Slide(
            "Human timing", "human_pct", 0, 100, "{:.0f} %", [(25, GREEN), (50, ORANGE), (100, RED)],
            tip="0 fights best; in simulated fights 50 % clearly lost damage without netherite.")),
        Module("Miss On Purpose", "Extra swings per 100 hits", inline=Slide(
            "Miss on purpose", "miss_per_100", 0, 30, "{:.0f}",
            [(3, RED), (6, ORANGE), (10, GREEN), (15, ORANGE), (30, RED)],
            tip="At 8, Intave gave no accuracy warnings in bot tests. With your own aim this is not tested yet.")),
        Module("Ping Compensation", "Has no effect on crits", inline=Slide(
            "Ping compensation", "ping_ms", 0, 100, "{:.0f} ms",
            tip="0, 50 and 100 ms gave identical fights.")),
    ]),
    ("Configs", "\ue74e", []),
    ("UI", "\ue790", [
        Module("Array List", "Active modules over your game", "ui_list", sliders=[
            Slide("Size", "ui_list_size", 60, 200, "{:.0f} %", step=5, tip="How big the list is on your screen."),
            Slide("Opacity", "ui_list_opacity", 30, 100, "{:.0f} %", step=5, tip="Lower means you see more of the game behind it."),
        ], toggles=[("Move while playing", "Colors and names keep moving in fights", "ui_list_live")], about="Drag it anywhere while this window is in front; near the left edge it turns around. "
                 "Not visible in exclusive fullscreen."),
        Module("List Header", "Logo and name on top of the list", "ui_header",
               about="You can also close it with the X on the list, which shows while this window is in front."),
        Module("Animations", "Sliding, fading and the logo", "ui_animations",
               about="This window always stops while you play. The list has its own switch for that, under Array List."),
        Module("Accent Color", "The color of everything that is on", colors=True,
               about="Also changes the list on top of the game."),
    ]),
    ("Discord", "\ue8bd", [
        Module("Hide From Share", "Only you can see the app", "ui_hidden",
               about="Screen shares, recordings and screenshots show what is behind this window and the module list. "
                     "The button in the taskbar and the Discord status stay visible."),
        Module("Discord Status", f"Shows \"Playing {APP_NAME}\"", "ui_discord", discord=True,
               about=f"Once: click Get an ID, make a new application called {APP_NAME}, copy its Application ID "
                     "and click Paste ID. Everyone who sees your profile sees the status."),
    ]),
    ("Log", "\ue8a5", []),
]


# Keys the game or this app already uses: Shift, Ctrl, Alt, Space, 0-9, W A S D E
TAKEN_KEYS = {0x10, 0x11, 0x12, VK_SPACE, *range(0x30, 0x3A), 0x57, 0x41, VK_S, 0x44, VK_E}
LIST_FILE    = os.path.join(os.path.dirname(LOG_DIR), "list.json")
KEY_FILE     = os.path.join(os.path.dirname(LOG_DIR), "keys.json")
OLD_KEY_FILE = os.path.join(os.path.dirname(LOG_DIR), "refill-key.txt")

CONFIG_DIR   = os.path.join(os.path.dirname(LOG_DIR), "configs")     # the ones saved under a name
CONFIG_FILE  = os.path.join(os.path.dirname(LOG_DIR), "settings.json")

def _config_parts() -> dict:
    """Every setting that is kept, with its range. None = a switch. The master switch always starts on."""
    parts = {}
    for _, _, modules in PAGES:
        for m in modules:
            for name in (m.switch, *(t[2] for t in m.toggles)):
                if name:
                    parts[name] = None
            for s in (*m.sliders, *([m.inline] if m.inline else [])):
                for name in filter(None, (s.name, getattr(s, "other", None))):
                    parts[name] = s.low / s.scale, s.high / s.scale, s.whole
    parts["miss_log"] = None
    return {name: area for name, area in parts.items() if name != "enabled" and not name.startswith(("ui_", "friend"))}

def _current_config() -> dict:
    return {name: getattr(settings, name) for name in _config_parts()}

def _renewed(saved: dict) -> dict:
    """Up to 1.34 there was one throw angle, and the app added up to 4 degrees to either side."""
    old = saved.get("throw_angle")
    if isinstance(old, (int, float)) and not isinstance(old, bool) and math.isfinite(old) and "throw_angle_low" not in saved:
        return {**saved, "throw_angle_low": max(30.0, old - 4.0), "throw_angle_high": min(89.0, old + 4.0)}
    return saved

def _use_config(saved: dict) -> None:
    """What is missing or makes no sense gets the default."""
    saved = _renewed(saved)
    for name, area in _config_parts().items():
        value, default = saved.get(name), getattr(Settings, name)
        if area is None:
            value = value if isinstance(value, bool) else default
        elif isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            value = default
        else:
            value = max(area[0], min(area[1], value))
            value = int(value) if area[2] else float(value)
        setattr(settings, name, value)
    settings.throw_angle_low, settings.throw_angle_high = sorted((settings.throw_angle_low, settings.throw_angle_high))

def _load_config(path: str) -> bool:
    try:
        with open(path, encoding="ascii") as file:
            saved = json.load(file)
    except (OSError, ValueError):
        return False
    if not isinstance(saved, dict):
        return False
    _use_config(saved)
    return True

def _save_config(path: str, more: dict = {}) -> bool:
    """First a new file, then the old one is replaced: a crash never leaves half a config."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".new", "w", encoding="ascii") as file:
            json.dump({**_current_config(), **more}, file, indent=1)
        os.replace(path + ".new", path)
        return True
    except OSError as exc:
        log.warning("Can't save the config: %s", exc)
        return False

def _key_name(vk: int) -> str:
    if vk == 0:
        return "None"
    if vk in (VK_MBUTTON, VK_XBUTTON1, VK_XBUTTON2):
        return f"Mouse {vk - 1}"
    if 0x41 <= vk <= 0x5A:
        return chr(vk)
    if 0x70 <= vk <= 0x87:
        return f"F{vk - 0x6F}"
    name = ctypes.create_unicode_buffer(40)
    ctypes.windll.user32.GetKeyNameTextW(ctypes.windll.user32.MapVirtualKeyW(vk, 0) << 16, name, 40)
    return name.value or f"Key {vk}"

KEY_USES   = {"trigger_key": "Hold the key to fight.", "swap_key": "Press the key to swap, hit and swap back.",
              "refill_key": "Press the key to refill your hotbar.",
              "throw_key": ""}      # the friends page explains its own

def _key_allowed(key: int) -> bool:
    return VK_MBUTTON <= key <= 0xFE and key not in TAKEN_KEYS and key != VK_ESCAPE

def _load_keys() -> None:
    saved = {}
    try:
        with open(OLD_KEY_FILE, encoding="ascii") as file:      # from 1.13.0 and 1.14.0
            saved["refill_key"] = int(file.read())
    except (OSError, ValueError):
        pass
    try:
        with open(KEY_FILE, encoding="ascii") as file:
            saved.update(json.load(file))
    except (OSError, ValueError, TypeError):
        pass        # never changed
    for name, key in saved.items():
        if name in ALL_KEYS and isinstance(key, int) and (key == 0 or _key_allowed(key)):
            setattr(settings, name, key)
    if "friend_key" not in saved and any(settings.friend_key == getattr(settings, name)
                                         for name in ALL_KEYS if name != "friend_key"):
        settings.friend_key = 0     # its default was already chosen for something else

def _save_keys() -> None:
    try:
        with open(KEY_FILE, "w", encoding="ascii") as file:
            json.dump({name: getattr(settings, name) for name in ALL_KEYS}, file)
    except OSError as exc:
        log.warning("Can't save the keys: %s", exc)

# ===== configs with a name: all settings and the keys =====
def _config_path(name: str) -> str:
    return os.path.join(CONFIG_DIR, name + ".json")

def _config_name(text: str) -> str:
    """What the config can be called, "" = nothing left of it."""
    name = " ".join("".join(c for c in text if c.isalnum() or c in " -_+").split())[:20].strip()
    # Windows keeps some names for itself.
    return "" if re.fullmatch(r"(?i)con|prn|aux|nul|(com|lpt)[0-9]", name) else name

def _config_names() -> list:
    try:
        return sorted((f[:-5] for f in os.listdir(CONFIG_DIR) if f.lower().endswith(".json")), key=str.lower)
    except OSError:
        return []       # none saved yet

def _all_keys() -> dict:
    return {name: getattr(settings, name) for name in ALL_KEYS}

def _save_named(name: str) -> bool:
    return _save_config(_config_path(name), {"keys": _all_keys()})

def _load_named(name: str) -> bool:
    if not _load_config(_config_path(name)):
        return False
    with open(_config_path(name), encoding="ascii") as file:
        keys = json.load(file).get("keys")
    if isinstance(keys, dict):
        keys = {**_all_keys(), **{k: v for k, v in keys.items() if k in ALL_KEYS}}
        used = [v for v in keys.values() if v]
        # Only a complete set that works: no key twice, none the game needs.
        if all(type(v) is int and (v == 0 or _key_allowed(v)) for v in keys.values()) and len(set(used)) == len(used):
            for key, value in keys.items():
                setattr(settings, key, value)
            _save_keys()
    return True

def _config_state(name: str) -> str:
    """"In use" while everything is exactly as in this config, else when it was saved."""
    try:
        with open(_config_path(name), encoding="ascii") as file:
            saved = json.load(file)
        keys = {**_all_keys(), **(saved.pop("keys", None) or {})}
        saved = _renewed(saved)
        if {k: saved.get(k, getattr(Settings, k)) for k in _config_parts()} == _current_config() and keys == _all_keys():
            return "In use"
        return time.strftime("Saved %d.%m. %H:%M", time.localtime(os.path.getmtime(_config_path(name))))
    except (OSError, ValueError, AttributeError):
        return "Broken file"


def _mix(a: str, b: str, share: float) -> str:
    pa, pb = ([int(c[i:i + 2], 16) for i in (1, 3, 5)] for c in (a, b))
    return "#" + "".join(f"{round(x + (y - x) * share):02x}" for x, y in zip(pa, pb))


def _set_accent(color: str) -> None:
    global BLUE, LIGHT, ROW_ON, LINE_ON
    settings.ui_accent = BLUE = color
    LIGHT   = _mix(color, "#ffffff", 0.5)
    ROW_ON  = _mix(ROW, color, 0.33)
    LINE_ON = _mix(LINE, color, 0.72)

def _discord_id(text: str) -> str:
    """The Application ID if this is one, else nothing."""
    text = text.strip()
    return text if text.isascii() and text.isdigit() and 17 <= len(text) <= 20 else ""


class DiscordStatus:
    """Tells the Discord app on this PC what is being played. Only the name, the version and since when."""
    PIPE, AGAIN = r"\\.\pipe\discord-ipc-", 15.0

    def __init__(self):
        self.text, self.pipe, self.used, self.refused = "Off", None, "", ""
        self.started, self.sent, self.retry = int(time.time()), 0.0, 0.0

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def _send(self, kind, message):
        """Returns Discord's answer."""
        data = json.dumps(message).encode()
        self.pipe.write(struct.pack("<II", kind, len(data)) + data)
        while True:
            kind, size = struct.unpack("<II", self._read(8))
            data = self._read(size)
            if kind == 3:           # ping
                self.pipe.write(struct.pack("<II", 4, len(data)) + data)
                continue
            return kind, json.loads(data)

    def _read(self, size):
        data = b""
        while len(data) < size:
            part = self.pipe.read(size - len(data))
            if not part:
                raise OSError("closed")
            data += part
        return data

    def _close(self):
        """Discord takes the status away by itself then."""
        if self.pipe:
            try:
                self.pipe.close()
            except OSError:
                pass
        self.pipe = None

    def _connect(self, wanted):
        for number in range(10):
            try:
                self.pipe = open(f"{self.PIPE}{number}", "r+b", buffering=0)
                break
            except OSError:
                continue
        else:
            self.text = "Discord isn't open"
            return
        kind, answer = self._send(0, {"v": 1, "client_id": wanted})
        if kind == 2:
            self._close()
            if answer.get("code") == 4000:
                self.refused, self.text = wanted, "Wrong ID"
            else:
                self.text = "Discord said no"
            return
        self.used, self.sent = wanted, 0.0

    def step(self):
        wanted, now = settings.ui_discord_id if settings.ui_discord else "", _clock()
        if self.pipe and wanted != self.used:
            self._close()
        if not wanted:
            self.text = "Paste an ID first" if settings.ui_discord else "Off"
            self.refused, self.retry = "", 0.0
            return
        if wanted == self.refused:
            return
        try:
            if not self.pipe:
                if now < self.retry and wanted == self.used:
                    return
                self.retry, self.used = now + self.AGAIN, wanted
                self._connect(wanted)
            if self.pipe and now - self.sent > 2 * self.AGAIN:       # also notices a restarted Discord
                kind, answer = self._send(1, {"cmd": "SET_ACTIVITY", "nonce": str(now), "args": {
                    "pid": os.getpid(), "activity": {"details": f"Version {APP_VERSION}",
                                                     "timestamps": {"start": self.started}}}})
                if kind == 2 or answer.get("evt") == "ERROR":
                    raise OSError("refused")
                self.sent, self.text = now, "Connected"
        except (OSError, ValueError, struct.error):
            self._close()
            self.text = "Trying again"

    def _run(self):
        while True:
            self.step()
            time.sleep(0.5)


def _load_look() -> "tuple | None":
    """Reads how it should look. Returns the place of the list if there is one."""
    try:
        with open(LIST_FILE, encoding="ascii") as file:
            saved = json.load(file)
        place = int(saved["x"]), int(saved["y"])
        settings.ui_list         = bool(saved["pinned"])
        settings.ui_header       = bool(saved.get("header", True))
        settings.ui_animations   = bool(saved.get("animations", True))
        settings.ui_list_live    = bool(saved.get("live", True))
        settings.ui_list_size    = max(60.0, min(200.0, float(saved.get("size", 100))))
        settings.ui_list_opacity = max(30.0, min(100.0, float(saved.get("opacity", 100))))
        settings.ui_hidden       = bool(saved.get("hidden", True))
        settings.ui_discord      = bool(saved.get("discord", False))
        settings.ui_discord_id   = _discord_id(str(saved.get("discord_id", "")))
        if saved.get("accent") in ACCENTS.values():
            _set_accent(saved["accent"])
        return place
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None     # never changed


_waves = {}

def _wave(at: float) -> str:
    """The accent color, brighter and darker again. at = place in the wave, 1 is one whole wave."""
    if BLUE not in _waves:
        _waves[BLUE] = [_mix(BLUE, "#ffffff", 0.12 + 0.63 * (0.5 - 0.5 * math.cos(math.pi * i / 32))) for i in range(64)]
    return _waves[BLUE][int(at * 64) % 64]


class Art:
    """Draws smooth round shapes: four times too big, then scaled down. tkinter can't do that."""
    BIG = 4

    def __init__(self):
        self.kept = {}

    def _keep(self, key, draw):
        if key not in self.kept:
            if len(self.kept) > 1500:
                self.kept.clear()
            self.kept[key] = ImageTk.PhotoImage(draw())
        return self.kept[key]

    def _new(self, w, h, back):
        return Image.new("RGB", (w * self.BIG, h * self.BIG), back)

    def box(self, w, h, fill, line, back):
        def draw():
            b, im = self.BIG, self._new(w, h, back)
            ImageDraw.Draw(im).rounded_rectangle((0, 0, w * b - 1, h * b - 1), CORNER * b,
                                                 fill=fill, outline=line, width=b)
            return im.resize((w, h), Image.LANCZOS)
        return self._keep(("box", w, h, fill, line, back), draw)

    def switch(self, on, back):
        """on = 0 to 1, in between while it moves."""
        on = round(on * 8) / 8

        def draw():
            b, im = self.BIG, self._new(44, 24, back)
            d = ImageDraw.Draw(im)
            d.rounded_rectangle((0, 0, 44 * b - 1, 24 * b - 1), CORNER * b, fill=_mix("#303034", BLUE, on))
            x = 3 + 20 * on
            d.rounded_rectangle((x * b, 3 * b, (x + 18) * b, 21 * b - 1), 3 * b, fill=_mix("#8c8f98", "#ffffff", on))
            return im.resize((44, 24), Image.LANCZOS)
        return self._keep(("switch", on, back, BLUE), draw)

    def slider(self, w, slide, back, value=None):
        """Dim zones over the whole range, bright ones up to the knob. value = where it is on its way."""
        place = lambda v: 9 + round((v - slide.low) / (slide.high - slide.low) * (w - 18))
        now   = slide.value if value is None else value
        knobs = [place(now)]
        if isinstance(slide, Range):
            knobs = sorted((place(now), place(slide.both[slide.part == slide.name])))
        begin, knob = knobs[0] if len(knobs) > 1 else 0, knobs[-1]      # the bright part is between them

        def draw():
            b, im = self.BIG, self._new(w, 18, back)
            bars, d = Image.new("RGB", im.size, back), None
            d, start = ImageDraw.Draw(bars), 0
            for top, color in slide.zones:
                end = (9 + (top - slide.low) / (slide.high - slide.low) * (w - 18)) if top < slide.high else w
                d.rectangle((start * b, 0, end * b, 18 * b), fill=_mix(back, color, 0.32))
                if knob > start and end > begin:
                    d.rectangle((max(start, begin) * b, 0, min(end, knob) * b, 18 * b), fill=color)
                start = end
            mask = Image.new("L", im.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 6 * b, w * b - 1, 12 * b), 2 * b, fill=255)
            im.paste(bars, (0, 0), mask)
            d = ImageDraw.Draw(im)
            for x in knobs:
                d.rectangle(((x - 7) * b, 0, (x + 7) * b, 18 * b - 1), fill=back)
            for x in knobs:
                d.rounded_rectangle(((x - 5) * b, b, (x + 5) * b, 17 * b), 3 * b, fill="#ffffff")
            return im.resize((w, 18), Image.LANCZOS)
        return self._keep(("slider", w, *knobs, slide.name, back), draw)

    def spinner(self, size, turn, back):
        """The logo, the brightest bar has moved on by turn thirds of a bar."""
        shades = (255, 229, 204, 153, 128, 102, 89, 77, 64, 51, 38, 26)

        def draw():
            n = size * self.BIG
            im = Image.new("RGB", (n, n), back)
            for i in range(12):
                bar = Image.new("L", (n, n), 0)
                ImageDraw.Draw(bar).rounded_rectangle((n * .70, n * .4625, n * .94, n * .5375), n * .02, fill=255)
                at, part = (i + turn // 3) % 12, turn % 3 / 3
                shade = max(round(shades[at] + (shades[(at + 1) % 12] - shades[at]) * part), 40)
                im.paste((shade,) * 3, (0, 0), bar.rotate(30 * i, Image.BICUBIC))
            return im.resize((size, size), Image.LANCZOS)
        return self._keep(("spinner", size, turn, back), draw)

    def pulse(self, color, step, back):
        """A dot with a ring that grows and fades, step 0 to 16. 16 = no ring."""
        def draw():
            b, im = self.BIG, self._new(24, 24, back)
            d, far = ImageDraw.Draw(im), 4 + step / 2
            if step < 16:
                d.rounded_rectangle(((12 - far) * b, (12 - far) * b, (12 + far) * b, (12 + far) * b), far * b * .6,
                                    outline=_mix(color, back, 0.25 + 0.75 * step / 16), width=b * 3 // 2)
            d.rounded_rectangle((8 * b, 8 * b, 16 * b - 1, 16 * b - 1), 2 * b, fill=color)
            return im.resize((24, 24), Image.LANCZOS)
        return self._keep(("pulse", color, step, back), draw)

    def stream(self, back):
        """A thin band of light, twice as wide as the window, so that it can flow without a gap."""
        def draw():
            im = Image.new("RGB", (2 * W, 1))
            for x in range(2 * W):
                share = 0.5 + 0.5 * math.cos(2 * math.pi * x / (W / 2))
                color = _mix(back, _mix(BLUE, LIGHT, share * 0.7), 0.15 + 0.85 * share * share)
                im.putpixel((x, 0), tuple(int(color[i:i + 2], 16) for i in (1, 3, 5)))
            return im.resize((2 * W, 2))
        return self._keep(("stream", BLUE, back), draw)

    def dot(self, color, back):
        def draw():
            im = self._new(8, 8, back)
            ImageDraw.Draw(im).rounded_rectangle((0, 0, 8 * self.BIG - 1, 8 * self.BIG - 1), 2 * self.BIG, fill=color)
            return im.resize((8, 8), Image.LANCZOS)
        return self._keep(("dot", color, back), draw)


def _active_modules() -> "list[str]":
    if not settings.enabled:        # then the app does nothing at all
        return []
    return [m.title for page in PAGES for m in page[2]
            if m.switch and not m.switch.startswith("ui_") and getattr(settings, m.switch)]


class ModuleList:
    """The active modules in a small window of their own, on top of the game."""
    def __init__(self, app, place):
        self.app, self.seen, self.at, self.grip, self.through = app, None, {}, None, None
        self.pictures, self.logo, self.names, self.cross = [], None, [], None
        self.colored, self.turn = [], 0      # items with their place in the wave
        self.font = tkfont.Font(root=app.root, family=FONT, size=-13, weight="bold")
        self.icons = tkfont.Font(root=app.root, family=ICONS, size=-9)
        self._measure()
        self.x, self.y = place or (app.root.winfo_screenwidth() - self.wide - 12, 12)
        # Back into view if that screen is gone.
        left, top, wide, high = (ctypes.windll.user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))
        self.x = max(left, min(self.x, left + wide - self.wide))
        self.y = max(top, min(self.y, top + high - self.row))
        self.on_left = self._near_left()

        self.win = win = tk.Toplevel(app.root, bg=SEE_THROUGH)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True, "-transparentcolor", SEE_THROUGH, "-alpha", settings.ui_list_opacity / 100)
        self.c = tk.Canvas(win, width=self.wide, height=self.row, bg=SEE_THROUGH, highlightthickness=0)
        self.c.pack()
        self.c.bind("<Button-1>", self._press)
        self.c.bind("<B1-Motion>", self._drag)
        self.c.bind("<ButtonRelease-1>", lambda e: self.save())

    def _px(self, size):
        return max(1, round(size * settings.ui_list_size / 100))

    def _measure(self):
        self.row, self.top, self.wide = self._px(26), self._px(38), self._px(230)
        self.font.configure(size=-self._px(13))
        self.icons.configure(size=-self._px(9))

    def _near_left(self):
        """In the left half of its screen the list turns around."""
        class Info(ctypes.Structure):
            _fields_ = [("size", ctypes.wintypes.DWORD), ("screen", ctypes.wintypes.RECT),
                        ("work", ctypes.wintypes.RECT), ("flags", ctypes.wintypes.DWORD)]
        u, info, middle = ctypes.windll.user32, Info(), self.x + self.wide // 2
        info.size = ctypes.sizeof(Info)
        u.MonitorFromPoint.restype = ctypes.wintypes.HMONITOR
        screen = u.MonitorFromPoint(ctypes.wintypes.POINT(middle, self.y), 2)
        u.GetMonitorInfoW(ctypes.wintypes.HMONITOR(screen), ctypes.byref(info))
        return middle < (info.screen.left + info.screen.right) // 2

    def save(self):
        self.grip = None
        try:
            with open(LIST_FILE, "w", encoding="ascii") as file:
                json.dump({"pinned": settings.ui_list, "x": self.x, "y": self.y, "size": settings.ui_list_size,
                           "opacity": settings.ui_list_opacity, "header": settings.ui_header,
                           "animations": settings.ui_animations, "live": settings.ui_list_live, "accent": settings.ui_accent,
                           "hidden": settings.ui_hidden, "discord": settings.ui_discord,
                           "discord_id": settings.ui_discord_id}, file)
        except OSError as exc:
            log.warning("Can't save how the app looks: %s", exc)

    def _press(self, event):
        far = self.wide - event.x if not self.on_left else event.x
        if settings.ui_header and event.y < self.top and self._px(140) <= far < self._px(172):
            settings.ui_header = False      # the X
            self.refresh()
            self.save()
        else:
            self.grip = event.x_root - self.x, event.y_root - self.y

    def _drag(self, event):
        if self.grip:
            self.x, self.y = event.x_root - self.grip[0], event.y_root - self.grip[1]
            self.win.geometry(f"+{self.x}+{self.y}")
            if self._near_left() != self.on_left:
                self.on_left = not self.on_left
                self._draw(jump=True)

    def restyle(self):
        """Another size, opacity or color. The edge it hangs on stays where it is."""
        before = self.wide
        self._measure()
        if not self.on_left:
            self.x += before - self.wide
        self.win.attributes("-alpha", settings.ui_list_opacity / 100)
        if self.seen:
            self._draw(jump=True)

    def refresh(self):
        """Draws the list again if something changed. Longest name first."""
        names = sorted(_active_modules(), key=self.font.measure, reverse=True)
        seen = (names, settings.ui_header) if settings.ui_list and (names or settings.ui_header) else None
        if seen != self.seen:
            self.seen, self.names = seen, names if seen else []
            self._draw()
        if seen:
            self._click_through(ctypes.windll.user32.GetForegroundWindow() != (self.app.handle and self.app.handle.value))

    def still(self):
        return not settings.ui_animations or not settings.ui_list_live and self.app._playing()

    def flow(self):
        """The colors run through the list. One command for the whole picture, that costs the clicks the least."""
        if not self.seen or self.still():
            return
        at, name, todo = _clock() / 3.5, str(self.c), []
        for i, (item, place, old) in enumerate(self.colored):
            color = _wave(place - at)
            if color != old:
                self.colored[i] = item, place, color
                todo.append(f"{name} itemconfigure {item} -fill {color}")
        if self.logo:
            self.turn = (self.turn + 1) % 36
            self.pictures[0] = self.app.art.spinner(self._px(22), self.turn, PANEL)
            todo.append(f"{name} itemconfigure {self.logo} -image {self.pictures[0]}")
        if todo:
            self.c.tk.eval(";".join(todo))

    def _draw(self, jump=False):
        c, names, art, px, left = self.c, self.names, self.app.art, self._px, self.on_left
        self.app._stop("list")
        c.delete("all")
        self.pictures, self.logo, self.cross, self.colored = [None], None, None, []
        if not self.seen:
            self.at = {}
            self.win.withdraw()
            return
        start = _clock() / 3.5

        def image(x, y, picture, tag, anchor="nw"):
            self.pictures.append(picture)
            return c.create_image(x, y, image=picture, anchor=anchor, tags=tag)

        def bar(x, y, w, h, place, tag):
            color = _wave(place - start)
            self.colored.append((c.create_rectangle(x, y, x + w, y + h, width=0, fill=color, tags=tag), place, color))

        top = 0
        if settings.ui_header:
            top, w, high = self.top, px(140), self.top - px(4)
            x = 0 if left else self.wide - w
            image(x, 0, art.box(w, high, PANEL, PANEL, SEE_THROUGH), "head")
            edges = [x + round(w * i / 20) for i in range(21)]
            for i, (a, b) in enumerate(zip(edges, edges[1:])):
                bar(a, high - px(2), b - a, px(2), (i if left else 20 - i) / 40, "head")
            self.pictures[0] = art.spinner(px(22), self.turn, PANEL)
            self.logo = c.create_image(x + px(18), high // 2 - 1, image=self.pictures[0], tags="head")
            c.create_text(x + px(35), high // 2 - 1, text=APP_NAME, fill=TEXT, anchor="w", font=self.font, tags="head")
            x = w + px(4) if left else x - px(28)
            image(x, 0, art.box(px(24), high, PANEL, PANEL, SEE_THROUGH), ("head", "cross"))
            c.create_text(x + px(12), high // 2, text="\ue8bb", fill=TEXT, font=self.icons, tags=("head", "cross"))

        # The rows are one block: each reaches under the longer one above it. So the last one is drawn first.
        gone  = [] if jump else [name for name in self.at if name not in names]
        moves = []
        for i, name in [(None, name) for name in gone] + list(enumerate(names))[::-1]:
            w, y = self.font.measure(name) + px(28), self.at[name] if i is None else top + i * self.row
            tag, x = f"gone{len(moves)}" if i is None else f"row{i}", 0 if left else self.wide - w
            under  = CORNER if i else 0
            image(x, -under, art.box(w, self.row + under, PANEL, PANEL, SEE_THROUGH), tag)
            edges = [round(self.row * k / 4) for k in range(5)]
            for a, b in zip(edges, edges[1:]):
                bar(0 if left else self.wide - px(3), a, px(3), b - a, 0.5 + (y + a) / self.row / 9, tag)
            place = 0.5 + (y + self.row / 2) / self.row / 9
            color = _wave(place - start)
            self.colored.append((c.create_text(x + px(15 if left else 12), self.row // 2, text=name, fill=color,
                                               anchor="w", font=self.font, tags=tag), place, color))
            out = -w if left else w
            if i is None:
                moves.append((tag, name, 0, out, y, y))
            else:
                moves.append((tag, name, 0 if jump or name in self.at else out, 0, y if jump else self.at.get(name, y), y))
        placed = {tag: (0, 0) for tag, *_ in moves}
        self.at = {name: y for name, y in self.at.items() if name in names}
        high, low = top + len(names) * self.row, max([y + self.row for *_, y in moves if gone], default=0)

        def size(high):
            c.configure(width=self.wide, height=high)
            self.win.geometry(f"{self.wide}x{high}+{self.x}+{self.y}")

        def draw(share):
            for tag, name, a, b, old, new in moves:     # from and to the side, the others up or down
                x, y = round(a + (b - a) * share), round(old + (new - old) * share)
                c.move(tag, x - placed[tag][0], y - placed[tag][1])
                placed[tag] = x, y
                if name in names:
                    self.at[name] = y
            if share == 1 and gone:
                for tag, name, *_ in moves:
                    if name in gone:
                        c.delete(tag)
                self.colored = [part for part in self.colored if c.type(part[0])]
                size(high)

        size(max(high, low))
        self.win.deiconify()
        self.app.hide()
        self._show_cross()
        if jump:
            draw(1)
        else:
            self.through = None
            self.app.animate("list", 220, draw, self.still)

    def _show_cross(self):
        """Only while the mouse can reach it."""
        self.c.itemconfigure("cross", state="hidden" if self.through is not False else "normal")

    def _click_through(self, on):
        """The mouse only touches the list while the app's own window is in front."""
        if on == self.through:
            return
        self.through = on
        u, handle = ctypes.windll.user32, ctypes.wintypes.HWND(int(self.win.wm_frame(), 16))
        style = u.GetWindowLongW(handle, -20) | 0x08080080      # never takes focus, not in the taskbar
        u.SetWindowLongW(handle, -20, style | 0x20 if on else style & ~0x20)
        self._show_cross()


def _loaded():
    """Closes the loading picture that the exe shows while it unpacks itself. Without the exe there is none."""
    try:
        import pyi_splash
        pyi_splash.close()
    except Exception:
        pass


class AppGUI:
    LEFT, RIGHT, TOP, LOW = 250, 654, 76, 480      # where the panels start
    NAV, STEP = 96, 36                              # first page in the sidebar, distance to the next
    HINT, ROWS = "Name of the config", 6            # Configs page: rows that fit
    SPARKS, NEAR = 15, 95                           # the dots in the header, and how close they connect

    def __init__(self, root: tk.Tk):
        self.root, self.art = root, Art()
        self.stop_flag = threading.Event()
        self.page, self.chosen = 0, {i: 0 for i in range(len(PAGES))}
        self.areas, self.sliders, self.dragged, self.grip = [], {}, None, None
        self.shown, self.turn, self.tip_for = {}, 0, None
        self.moving, self.pictures = {}, {}     # running animations, image of every canvas item
        self.boxes, self.switches, self.over = {}, {}, None
        self.bars, self.mouse, self.frame_no, self.status_color = {}, None, 0, GREY
        self.discord = DiscordStatus()
        self.sure = None            # what was clicked once and needs a second click
        self.config, self.scroll = "", 0        # the chosen config, and how far its list is scrolled
        self.kept_config = None

        place = _load_look()
        root.withdraw()         # shown once it is finished
        root.title(f"{APP_NAME} v{APP_VERSION}")
        root.configure(bg=BG)
        try:
            root.iconbitmap(default=ICON)
        except tk.TclError:
            pass
        x, y = (root.winfo_screenwidth() - W) // 2, (root.winfo_screenheight() - H) // 2
        root.geometry(f"{W}x{H}+{max(0, x)}+{max(0, y)}")
        self.c = tk.Canvas(root, width=W, height=H, bg=BG, highlightthickness=0)
        self.c.pack()

        self._frame()
        self.log_box = tk.Text(self.c, state="disabled", bg=PANEL, fg="#b9bcc6", bd=0, wrap="none",
                               highlightthickness=0, font=("Consolas", 9))
        self.log_window = self.c.create_window(self.LEFT + 16, self.TOP + 14, window=self.log_box, anchor="nw",
                                               width=W - self.LEFT - 48, height=318, state="hidden")
        self.name_box = tk.Entry(self.c, bg=ROW, fg=DIM, insertbackground=TEXT, bd=0, highlightthickness=0,
                                 selectbackground=BLUE, font=(FONT, 11))
        self.name_box.insert(0, self.HINT)
        self.name_box.bind("<FocusIn>", lambda _event: self._name_hint(False))
        self.name_box.bind("<FocusOut>", lambda _event: self._name_hint(True))
        self.name_box.bind("<Return>", lambda _event: self._new_config())
        self.name_window = self.c.create_window(self.LEFT + 28, self.TOP + 34, window=self.name_box, anchor="w",
                                                width=212, height=24, state="hidden")
        for event, handler in (("<Button-1>", self._press), ("<B1-Motion>", self._move),
                               ("<ButtonRelease-1>", self._release), ("<Motion>", self._hover),
                               ("<MouseWheel>", self._wheel), ("<Leave>", self._leave)):
            self.c.bind(event, handler)
        root.bind("<Key>", self._key)
        root.bind("<FocusOut>", lambda _event: self._bind())      # back in the game: stop waiting

        # ===== start worker =====
        self.worker = threading.Thread(target=_worker_loop, args=(self.stop_flag,), daemon=True)
        self.worker.start()

        self.seen_settings   = None
        self.seen_switches   = None
        self.logged_settings = None
        self.settings_time   = 0.0

        root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._borderless()
        self.list = ModuleList(self, place)
        self.hide()
        self._show_page()
        root.attributes("-alpha", 0.0)
        root.deiconify()
        _loaded()
        self.animate("window", 260, lambda share: root.attributes("-alpha", share))
        self._enter()
        self.discord.start()
        root.after(50, self._tick)
        root.after(100, self._flow)
        root.after(100, self._list_flow)

    # ===== drawing =====
    def _borderless(self):
        """No Windows title bar and slightly soft corners, but still a normal window in the taskbar."""
        try:
            u, g = ctypes.windll.user32, ctypes.windll.gdi32
            self.root.update_idletasks()
            handle = ctypes.wintypes.HWND(u.GetParent(self.root.winfo_id()))
            self.handle = handle
            style = u.GetWindowLongW(handle, -16) & ~0x00C40000         # caption, sizing frame
            u.SetWindowLongW(handle, -16, style)
            u.SetWindowPos(handle, None, 0, 0, W, H, 0x0002 | 0x0004 | 0x0010 | 0x0020)
            g.CreateRoundRectRgn.restype = ctypes.wintypes.HRGN
            u.SetWindowRgn(handle, ctypes.wintypes.HRGN(g.CreateRoundRectRgn(0, 0, W + 1, H + 1, 2 * CORNER, 2 * CORNER)), True)
        except Exception:
            self.handle = None      # then it keeps the normal title bar
            self.root.resizable(False, False)

    def hide(self):
        """Keeps both windows out of screen shares, or lets them in again."""
        if not self.handle:
            return
        u, how = ctypes.windll.user32, 0x11 if settings.ui_hidden else 0     # needs Windows 10 2004
        for handle in (self.handle, ctypes.wintypes.HWND(int(self.list.win.wm_frame(), 16))):
            now = ctypes.wintypes.DWORD()
            u.GetWindowDisplayAffinity(handle, ctypes.byref(now))
            if now.value != how and not u.SetWindowDisplayAffinity(handle, how):
                log.warning("Windows can't hide the app from screen shares")

    def _image(self, x, y, image, tag, anchor="nw"):
        item = self.c.create_image(x, y, image=image, anchor=anchor, tags=tag)
        self.pictures[item] = image         # tkinter drops images that nobody keeps
        return item

    def _set_image(self, item, image):
        if item in self.pictures:           # else it was removed in the meantime
            self.pictures[item] = image
            self.c.itemconfigure(item, image=image)

    def _button(self, x, y, w, h, fill, line, back, tag, kind, what=None):
        """A box that lights up under the mouse."""
        self.boxes[kind, what] = self._image(x, y, self.art.box(w, h, fill, line, back), tag), w, h, fill, line, back
        self.areas.append((x, y, x + w, y + h, kind, what))

    # ===== animations =====
    def _playing(self):
        """Then nothing moves here: every bit of drawing takes time away from the clicks."""
        return _active or _refill_active or (_in_game and _clock() - _last_packet < STALE_AFTER)

    def _still(self):
        return not settings.ui_animations or self._playing()

    def animate(self, key, ms, draw, still=None):
        """Calls draw with 0 to 1, fast at first. Straight to 1 while playing."""
        self._stop(key)
        started, still = _clock(), still or self._still

        def step():
            share = 1.0 if still() else min(1.0, (_clock() - started) * 1000 / ms)
            self.moving.pop(key, None)
            draw(1 - (1 - share) ** 3)
            if share < 1:
                self.moving[key] = self.root.after(15, step)
        step()

    def _stop(self, key):
        if key in self.moving:
            self.root.after_cancel(self.moving.pop(key))

    def _slide_in(self, tag, far=12):
        """The parts of a panel come up one after the other, their texts fade in."""
        c, parts = self.c, {}
        for item in c.find_withtag(tag):
            part = next((int(t[4:]) for t in c.gettags(item) if t.startswith("part")), 0)
            parts.setdefault(part, []).append(item)
        values = {value for rows in self.sliders.values() for _, value, _, _ in rows}   # have their own colors
        at    = dict.fromkeys(parts, 0)
        texts = {part: [(i, c.itemcget(i, "fill")) for i in items if c.type(i) == "text" and i not in values]
                 for part, items in parts.items()}
        late  = 0.45 / max(1, max(parts, default=0))

        def draw(share):
            share = 1 - (1 - share) ** (1 / 3)      # even again, every part gets its own curve
            for part in parts:
                own = 1 - (1 - max(0.0, min(1.0, (share - part * late) / 0.55))) ** 3 if share < 1 else 1
                y   = round(far * (1 - own))
                if y != at[part]:
                    for item in parts[part]:
                        c.move(item, 0, y - at[part])
                    at[part] = y
                for item, color in texts[part]:
                    c.itemconfigure(item, fill=_mix(ROW, color, own))
        self.animate(tag, 300, draw)

    def _enter(self):
        self._slide_in("left")
        self._slide_in("right")

    def _nudge(self, page, on):
        """A page name moves a bit to the right under the mouse."""
        tag = f"nav{page}"
        if not self.c.find_withtag(tag):
            return
        at = [round(self.c.coords(tag)[0] - 46)]    # where the last movement stopped

        def draw(share):
            x = round(4 * (share if on else 1 - share))
            self.c.move(tag, x - at[0], 0)
            at[0] = x
        self.animate(("nudge", page), 130, draw)

    def _light(self, key, on):
        def draw(share):
            if key in self.boxes:
                item, w, h, fill, line, back = self.boxes[key]
                share = round((share if on else 1 - share) * 6) / 6
                self._set_image(item, self.art.box(w, h, fill, _mix(line, "#ffffff", 0.3 * share), back))
        self.animate(("light", key), 130, draw)

    def _text(self, x, y, text, tag, color=TEXT, size=10, bold=False, anchor="w", width=0, font=FONT):
        return self.c.create_text(x, y, text=text, fill=color, anchor=anchor, width=width, tags=tag,
                                  font=(font, size, "bold") if bold else (font, size))

    def _frame(self):
        """Everything that is the same on every page."""
        art, tag = self.art, "frame"
        self._image(0, 0, art.box(W, H, BG, "#303034", BG), tag)
        self._image(12, 12, art.box(222, H - 24, SIDE, "#222225", BG), tag)
        self.stream = self._image(-W, 1, art.stream(BG), (tag, "fx"))
        self.logo = self._image(26, 28, art.spinner(44, 0, SIDE), tag)
        self._text(82, 42, APP_NAME, tag, size=13, bold=True)
        self._text(82, 61, f"v{APP_VERSION}", tag, DIM, 9)
        self._button(W - 92, 22, 36, 36, ROW, LINE, BG, tag, "minimize")
        self._text(W - 74, 40, "\ue921", tag, size=9, anchor="center", font=ICONS)
        self._button(W - 48, 22, 36, 36, ROW, LINE, BG, tag, "close")
        self.marker = self._image(22, self.NAV + 3, art.box(3, 26, BLUE, BLUE, SIDE), tag)
        self._text(W - 30, 40, "\ue8bb", tag, size=9, anchor="center", font=ICONS)
        self.lines  = [self.c.create_line(0, 0, 0, 0, state="hidden", tags=(tag, "fx")) for _ in range(40)]
        self.sparks = []
        for _ in range(self.SPARKS):
            x, y, way = random.uniform(self.LEFT + 190, W - 110), random.uniform(12, 66), random.uniform(0, 2 * math.pi)
            item = self._image(x, y, art.box(3, 3, LINE_ON, LINE_ON, BG), (tag, "fx"), "center")
            self.sparks.append([x, y, 0.35 * math.cos(way), 0.2 * math.sin(way), item])
        self.status_dot = self._image(self.LEFT - 2, 28, art.pulse(GREY, 16, BG), tag)
        self.status = self._text(self.LEFT + 22, 40, "", tag, size=11, bold=True)

        h = H - 14 - self.LOW
        self._image(self.LEFT, self.LOW, art.box(390, h, PANEL, LINE, BG), tag)
        self._text(self.LEFT + 20, self.LOW + 24, "Live", tag, size=11, bold=True)
        self.live = {}
        for i, name in enumerate(("State", "Charge", "In the air", "Target")):
            x, y = self.LEFT + 14 + (i % 2) * 184, self.LOW + 44 + (i // 2) * 46
            self._image(x, y, art.box(178, 40, ROW, ROW, PANEL), tag)
            self._text(x + 12, y + 20, name, tag, DIM, 9)
            self.live[name] = self._text(x + 166, y + 20, "-", tag, size=10, bold=True, anchor="e")

        self._image(self.RIGHT, self.LOW, art.box(372, h, PANEL, LINE, BG), tag)
        self.help_title = self._text(self.RIGHT + 20, self.LOW + 24, "", tag, size=11, bold=True)
        self.help = self._text(self.RIGHT + 20, self.LOW + 42, "", tag, DIM, 9, anchor="nw", width=334)
        x = self.RIGHT + 20
        for color, text, step in ((GREEN, "Recommended", 112), (ORANGE, "Careful", 76), (RED, "Not recommended", 0)):
            self._image(x, H - 40, art.dot(color, PANEL), tag)
            self._text(x + 14, H - 36, text, tag, DIM, 8)
            x += step

    def _show_page(self):
        """Draws the sidebar and the two upper panels again."""
        c, art, tag = self.c, self.art, "page"
        for key in ("left", "right", "glide", "bar", *(k for k in self.moving if k[0] in ("light", "nudge"))):
            self._stop(key)
        for item in c.find_withtag(tag):
            self.pictures.pop(item, None)
        c.delete(tag)
        self.sliders, self.switches, self.bars, self.over = {}, {}, {}, None
        self.areas = self.areas[:3]         # minimize, close and default
        self.boxes = {key: box for key, box in self.boxes.items() if key[0] in ("minimize", "close")}
        for i, (name, icon, _) in enumerate(PAGES):
            y, on = self.NAV + i * self.STEP, i == self.page
            self._button(22, y, 202, 32, *("#212124", "#303034") if on else (SIDE, SIDE), SIDE, tag, "page", i)
            part = (tag, f"nav{i}")
            self._text(46, y + 16, icon, part, TEXT if on else DIM, 12, anchor="center", font=ICONS)
            self._text(68, y + 16, name, part, TEXT if on else DIM, 11)

        c.tag_raise(self.marker)
        self._text(36, 446, "Active", tag, DIM, 9, bold=True)
        self._button(190, 430, 34, 30, ROW_ON if settings.ui_list else ROW, LINE_ON if settings.ui_list else LINE,
                     SIDE, tag, "pin")
        self._text(207, 445, "\ue718", tag, TEXT if settings.ui_list else DIM, 9, anchor="center", font=ICONS)
        names = _active_modules()
        self.dots = []
        gap = min(16, 150 // max(1, len(names)))
        for i, name in enumerate(names):
            self.dots.append(self._image(30, 471 + i * gap, art.dot(_wave(i / 9 - _clock() / 3.5), SIDE), tag))
            self._text(46, 475 + i * gap, name, tag, size=9)
        if not names:
            self._text(30, 475, "Nothing, Triggerbot is off", tag, DIM, 9)

        modules, h = PAGES[self.page][2], self.LOW - 14 - self.TOP
        here = PAGES[self.page][0]
        c.itemconfigure(self.log_window, state="normal" if here == "Log" else "hidden")
        c.itemconfigure(self.name_window, state="normal" if here == "Configs" else "hidden")
        if here == "Configs":
            self._show_configs(h)
            return
        if not modules:
            self._image(self.LEFT, self.TOP, art.box(W - 14 - self.LEFT, h, PANEL, LINE, BG), tag)
            y = self.TOP + h - 46
            self._switch(self.LEFT + 18, y + 5, "miss_log", PANEL, tag)
            self._text(self.LEFT + 74, y + 17, "Show every click", tag)
            self._button(W - 164, y, 134, 34, ROW, LINE, PANEL, tag, "logs")
            self._text(W - 97, y + 17, "Open logs folder", tag, size=9, anchor="center")
            self._help("Log", "Every session is also saved as a file. Only times and numbers: no names, chat or server.")
            return

        self._image(self.LEFT, self.TOP, art.box(390, h, PANEL, LINE, BG), tag)
        self._image(self.RIGHT, self.TOP, art.box(372, h, PANEL, LINE, BG), tag)
        for i, m in enumerate(modules):
            tag = ("page", "left", f"part{i}")
            x, y, on = self.LEFT + 14, self.TOP + 15 + i * 91, i == self.chosen[self.page]
            fill = ROW_ON if on else ROW
            self._button(x, y, 362, 82, fill, LINE_ON if on else LINE, PANEL, tag, "module", i)
            if m.switch and getattr(settings, m.switch):
                self.bars[m.switch] = self._image(x + 7, y + 41, art.box(3, 32, BLUE, BLUE, fill), tag, "w"), fill
            self._text(x + 18, y + 31, m.title, tag, size=12)
            self._text(x + 18, y + 53, m.text, tag, _mix(fill, "#ffffff", 0.5), 9)
            if m.switch:
                self._switch(x + 302, y + 29, m.switch, fill, tag)
            if m.colors:
                self._image(x + 302, y + 29, art.box(44, 24, BLUE, BLUE, fill), tag)
            if m.inline:
                self._slider(m.inline, x + 214, y + 42, 132, fill, x + 346, y + 24, tag)

        tag = ("page", "right")
        m = modules[self.chosen[self.page]]
        self._text(self.RIGHT + 20, self.TOP + 28, m.title if len(m.title) > 14 else f"{m.title} Settings", tag, size=12, bold=True)
        rows = list(m.sliders) + ([m.inline] if m.inline else [])
        gap  = 80 if len(rows) + len(m.toggles) < 5 else 65
        up   = 0 if gap == 80 else 5
        for i, slide in enumerate(rows):
            x, y, tag = self.RIGHT + 14, self.TOP + 56 + i * gap, ("page", "right", f"part{i}")
            self._image(x, y, art.box(344, gap - 8 + up // 2, ROW, ROW, PANEL), tag)
            self._text(x + 16, y + 22 - up, slide.label, tag)
            self._slider(slide, x + 14, y + 41 - up, 316, ROW, x + 328, y + 22 - up, tag)
        for i, (label, small, name) in enumerate(m.toggles, len(rows)):
            x, y, tag = self.RIGHT + 14, self.TOP + 56 + i * gap, ("page", "right", f"part{i}")
            self._image(x, y, art.box(344, gap - 8 + up // 2, ROW, ROW, PANEL), tag)
            self._text(x + 16, y + 26 - up, label, tag)
            self._text(x + 16, y + 47 - up, small, tag, DIM, 9)
            self._switch(x + 284, y + 24 - up, name, ROW, tag)
        tag = ("page", "right")
        if m.bind:
            on = _binding == m.bind
            self._button(self.RIGHT + 224, self.TOP + 10, 134, 36, ROW_ON if on else ROW, LINE_ON if on else LINE,
                         PANEL, tag, "bind", m.bind)
            self._text(self.RIGHT + 291, self.TOP + 28, "Press a key..." if on else
                       f"Key: {_key_name(getattr(settings, m.bind))}", tag, size=9, bold=True, anchor="center")
        if m.friends:
            x, y = self.RIGHT + 14, self.TOP + 56
            self._image(x, y, art.box(344, 72, ROW, ROW, PANEL), tag)
            self._text(x + 16, y + 36, f"Friends right now: {len(_friends)}", tag)
            self._button(x + 194, y + 18, 134, 36, PANEL, LINE, ROW, tag, "unfriend")
            self._text(x + 261, y + 36, "Remove all", tag, size=9, bold=True, anchor="center")
        elif m.discord:
            for i, (label, small, button, kind) in enumerate((
                    ("Connection", self.discord.text, "Paste ID", "paste_id"),
                    ("Application ID", "Saved" if settings.ui_discord_id else "None yet", "Get an ID", "get_id"))):
                x, y, tag = self.RIGHT + 14, self.TOP + 56 + i * 80, ("page", "right", f"part{i}")
                self._image(x, y, art.box(344, 72, ROW, ROW, PANEL), tag)
                self._text(x + 16, y + 26, label, tag)
                self._text(x + 16, y + 47, small, tag, GREEN if small == "Connected" else DIM, 9)
                self._button(x + 194, y + 18, 134, 36, PANEL, LINE, ROW, tag, kind)
                self._text(x + 261, y + 36, button, tag, size=9, bold=True, anchor="center")
        elif m.colors:
            for i, (name, color) in enumerate(ACCENTS.items()):
                x, y, on = self.RIGHT + 14 + i % 2 * 176, self.TOP + 56 + i // 2 * 58, color == settings.ui_accent
                self._button(x, y, 168, 50, ROW_ON if on else ROW, LINE_ON if on else LINE, PANEL, tag, "color", color)
                self._image(x + 14, y + 14, art.box(22, 22, color, color, ROW_ON if on else ROW), tag)
                self._text(x + 48, y + 25, name, tag, bold=on)
        elif not rows and not m.toggles:
            self._text(self.RIGHT + 20, self.TOP + 66, "Nothing to adjust, just on or off.", tag, DIM, 9)
        self._about(m)

    def _about(self, m):
        use = KEY_USES.get(m.bind, "") if m.bind not in SWITCH_KEYS else "The key turns it on and off in the game."
        self._help(m.title, " ".join(filter(None, (m.about or (m.inline.tip if m.inline else ""),
                                                   use))))

    def _switch(self, x, y, name, back, tag):
        self.switches[name] = self._image(x, y, self.art.switch(getattr(settings, name), back), tag), back
        self.areas.append((x - 4, y - 4, x + 48, y + 28, "switch", name))

    def _slider(self, slide, x, y, w, back, value_x, value_y, tag):
        image = self._image(x, y, self.art.slider(w, slide, back), tag)
        value = self._text(value_x, value_y, "", tag, size=10, bold=True, anchor="e")
        self.sliders.setdefault(slide, []).append((image, value, w, back))
        self.areas.append((x - 4, y - 6, x + w + 4, y + 24, "slider", (slide, x, w)))
        self._show_value(slide)

    def _glide(self, slide, before):
        """After a click the knob runs to its new place."""
        def draw(share):
            value = before + (slide.value - before) * share
            for image, _, w, back in self.sliders.get(slide, ()):
                self._set_image(image, self.art.slider(w, slide, back, value))
        self.animate("glide", 160, draw)

    def _show_value(self, slide):
        color = slide.color()
        for image, value, w, back in self.sliders.get(slide, ()):
            self._set_image(image, self.art.slider(w, slide, back))
            self.c.itemconfigure(value, text=slide.text(), fill=TEXT if color == GREY else color)

    def _show_configs(self, h):
        """Left the saved configs, right what can be done with the chosen one."""
        art, names, left, right = self.art, _config_names(), ("page", "left"), ("page", "right")
        if self.config not in names:
            self.config = next((name for name in names if _config_state(name) == "In use"), names[0] if names else "")
        self.scroll = max(0, min(self.scroll, len(names) - self.ROWS))
        self._image(self.LEFT, self.TOP, art.box(390, h, PANEL, LINE, BG), "page")
        self._image(self.RIGHT, self.TOP, art.box(372, h, PANEL, LINE, BG), "page")
        x, y = self.LEFT + 14, self.TOP + 15
        self._image(x, y, art.box(238, 38, ROW, LINE, PANEL), "page")
        self._button(x + 246, y, 116, 38, ROW_ON, LINE_ON, PANEL, "page", "new_config")
        self._text(x + 304, y + 19, "Save as new", "page", size=9, bold=True, anchor="center")
        more = len(names) > self.ROWS
        for i, name in enumerate(names[self.scroll:self.scroll + self.ROWS]):
            on, state, y, part = name == self.config, _config_state(name), self.TOP + 66 + i * 52, (*left, f"part{i}")
            fill, wide = ROW_ON if on else ROW, 350 if more else 362
            self._button(x, y, wide, 46, fill, LINE_ON if on else LINE, PANEL, part, "config", name)
            self._text(x + 16, y + 23, name, part, size=11)
            self._text(x + wide - 14, y + 23, state, part, GREEN if state == "In use" else RED if state == "Broken file"
                       else _mix(fill, "#ffffff", 0.5), 9, anchor="e")
        if more:
            high = 306 * self.ROWS // len(names)
            self._image(x + 358, self.TOP + 66 + (306 - high) * self.scroll // (len(names) - self.ROWS),
                        art.box(4, high, LINE_ON, LINE_ON, PANEL), "page")
        if not names:
            self._text(x + 4, self.TOP + 84, "Nothing saved yet. Type a name and click Save as new.", left, DIM)

        self._text(self.RIGHT + 20, self.TOP + 28, self.config or "Configs", right, size=12, bold=True)
        self._button(self.RIGHT + 224, self.TOP + 10, 134, 36, ROW, LINE, PANEL, right, "config_folder")
        self._text(self.RIGHT + 291, self.TOP + 28, "Open folder", right, size=9, bold=True, anchor="center")
        rows = (("Use it", "All settings and keys", "Load", "load_config"),
                ("Overwrite", "With your current settings", "Save", "save_config"),
                ("Remove", "Your current settings stay", "Delete", "delete_config")) if self.config else ()
        for i, (label, small, button, kind) in enumerate((
                *rows, ("Set to default", "Every switch and slider, not the keys", "Reset", "default"))):
            x, y, tag = self.RIGHT + 14, self.TOP + 56 + i * 80, (*right, f"part{i}")
            self._image(x, y, art.box(344, 72, ROW, ROW, PANEL), tag)
            self._text(x + 16, y + 26, label, tag)
            self._text(x + 16, y + 47, small, tag, DIM, 9)
            self._button(x + 214, y + 18, 114, 36, PANEL, LINE, ROW, tag, kind)
            sure = self.sure == (kind, "" if kind == "default" else self.config)
            self._text(x + 271, y + 36, "Click again" if sure else button, tag, ORANGE if sure else TEXT, 9, True, "center")
        self._help("Configs", "Your settings always save by themselves. Here you can also keep them under a name and "
                              "switch between them. A friend's config works too: put the file into the folder.")

    def _name_hint(self, on):
        """The grey text in the empty name field."""
        text = self.name_box.get()
        if on and not text.strip() or not on and text == self.HINT:
            self.name_box.delete(0, "end")
            if on:
                self.name_box.insert(0, self.HINT)
        self.name_box.configure(fg=DIM if self.name_box.get() == self.HINT else TEXT)

    def _new_config(self):
        text = self.name_box.get()
        name = _config_name("" if text == self.HINT else text)
        same = next((old for old in _config_names() if old.lower() == name.lower()), None)
        if not name:
            self.name_box.focus_set()
            self._help("It needs a name", "Type a name on the left first: letters, numbers, spaces, - _ or +.")
        elif same:
            self.config = same
            self._show_page()
            self._help("Name already used", f"To replace {same}, click Save on the right. Or type another name.")
        else:
            done = _save_named(name)
            if done:
                self.config, names = name, _config_names()
                self.scroll = names.index(name) - self.ROWS + 1 if name in names else 0
                self.name_box.delete(0, "end")
                self.c.focus_set()
                self._name_hint(True)
            self._show_page()
            self._help(*((f"{name} saved", "Later changes don't touch it until you click Save on the right.") if done else
                         ("Could not save", "The Log page says why.")))

    def _use_button(self, kind, sure):
        """Load, Save or Delete for the chosen config. Save and Delete need a second click."""
        name = self.config
        if kind != "load_config" and sure != (kind, name):
            self.sure = kind, name
            self._show_page()
            self._help(f"{'Overwrite' if kind == 'save_config' else 'Delete'} {name}?", "Click again to do it.")
            return
        if kind == "load_config":
            done, text = _load_named(name), (f"{name} loaded", "Every setting and key is from this config now.")
            if done:
                self._keep_config()
        elif kind == "save_config":
            done, text = _save_named(name), (f"{name} saved", "It has your current settings and keys now.")
        else:
            try:
                os.remove(_config_path(name))
                done, text = True, (f"{name} deleted", "Your current settings are still the same.")
            except OSError as exc:
                done, text = False, None
                log.warning("Can't delete the config: %s", exc)
        log.info("CONFIG %s %s", kind[:-7], "done" if done else "failed")
        self.seen_switches = self._switch_state()
        self._show_page()
        self._help(*(text if done else ("That didn't work", "The file is missing or broken.")))

    def _open_configs(self):
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            os.startfile(CONFIG_DIR)
        except OSError as exc:
            log.warning("Can't open the configs folder: %s", exc)

    def _help(self, title, text):
        self.c.itemconfigure(self.help_title, text=title)
        self.c.itemconfigure(self.help, text=text)

    # ===== mouse =====
    def _at(self, event):
        for x0, y0, x1, y1, kind, what in reversed(self.areas):
            if x0 <= event.x < x1 and y0 <= event.y < y1:
                return kind, what
        return None, None

    def _bind(self, name=""):
        """Waits for a new key for this setting, "" = stop waiting."""
        global _binding, _mouse_bind
        if name != _binding:
            _binding, _mouse_bind = name, 0
            self._show_page()
            if name:
                self._help("New key", "Press a key or mouse button 3, 4 or 5. Delete = no key, Esc = keep the old one.")

    def _key(self, event):
        self._new_key(event.keycode)

    def _new_key(self, key):
        """The next key after a click on a key button."""
        if not _binding:
            return
        if key == VK_DELETE:
            key = 0
        elif key != VK_ESCAPE:
            same = [m.title for page in PAGES for m in page[2]
                    if m.bind and m.bind != _binding and getattr(settings, m.bind) == key]
            if same or not _key_allowed(key):
                self._help("Key already used", f"{same[0] if same else 'The game or this app'} already uses that key. "
                                               "Try another one, or Esc to keep the old one.")
                return
        if key != VK_ESCAPE:
            setattr(settings, _binding, key)
            _save_keys()
        self._bind()

    def _press(self, event):
        kind, what = self._at(event)
        if kind == "bind":
            self.root.focus_force()
            self._bind("" if _binding == what else what)
            return
        self._bind()
        sure, self.sure = self.sure, None
        if sure and kind != sure[0]:
            self._show_page()       # no longer says "Click again"
        if kind == "slider":
            what[0].pick(self._slider_value(what, event.x))
            self.dragged, before = what, what[0].value
            self._drag(event)
            self._glide(what[0], before)
        elif kind == "switch":
            on = not getattr(settings, what)
            setattr(settings, what, on)
            self._looks_changed(what)
            self.seen_switches = self._switch_state()
            self._show_page()
            item, back = self.switches[what]
            self.animate("switch", 140, lambda share: self._set_image(
                item, self.art.switch(share if on else 1 - share, back)))
            if on and what in self.bars:
                bar, fill = self.bars[what]
                self.animate("bar", 260, lambda share: self._set_image(
                    bar, self.art.box(3, max(3, round(32 * share)), BLUE, BLUE, fill)))
        elif kind == "module" and what != self.chosen[self.page]:
            self.chosen[self.page] = what
            self._show_page()
            self._slide_in("right")
        elif kind == "default":
            self._set_default(sure == ("default", ""))
        elif kind == "config":
            self.config = what
            self._show_page()
            self._slide_in("right")
        elif kind == "new_config":
            self._new_config()
        elif kind in ("load_config", "save_config", "delete_config"):
            self._use_button(kind, sure)
        elif kind == "config_folder":
            self._open_configs()
        elif kind == "paste_id":
            self._paste_id()
        elif kind == "get_id":
            webbrowser.open("https://discord.com/developers/applications")
        elif kind == "page" and what != self.page:
            start, self.page = self.c.coords(self.marker)[1], what
            self._show_page()
            self.animate("marker", 190, lambda share: self.c.coords(
                self.marker, 22, start + (self.NAV + 3 + what * self.STEP - start) * share))
            self._enter()
        elif kind == "pin":
            settings.ui_list = not settings.ui_list
            self._looks_changed("ui_list")
            self._show_page()
        elif kind == "color":
            _set_accent(what)
            self._set_image(self.marker, self.art.box(3, 26, BLUE, BLUE, SIDE))
            self._set_image(self.stream, self.art.stream(BG))
            for spark in self.sparks:
                self._set_image(spark[4], self.art.box(3, 3, LINE_ON, LINE_ON, BG))
            self.shown.pop(self.status, None)       # draws the dot next to it again
            self.list.restyle()
            self._looks_changed("ui_accent")
            self._show_page()
        elif kind == "unfriend":
            _set_friends(())
            self._show_page()
        elif kind == "logs":
            self._open_logs()
        elif kind == "close":
            self._on_close()
        elif kind == "minimize":
            if self.handle:
                ctypes.windll.user32.ShowWindow(self.handle, 6)
            else:
                self.root.iconify()
        elif kind is None:
            left, top = self._corner()
            self.grip = event.x_root - left, event.y_root - top

    def _set_default(self, sure):
        """The first click asks, the second one does it."""
        if not sure:
            self.sure = "default", ""
            self._show_page()
            self._help("Set everything to default?", "Click again to put every switch and slider back. "
                                                     "Your keys and the look of the app stay.")
            return
        _use_config({})
        self._keep_config()
        log.info("SETTINGS set to default")
        self.seen_switches = self._switch_state()
        self._show_page()
        self._help("Back to default", "Every switch and slider is back. Your keys and the look of the app stayed.")

    def _keep_config(self):
        """The current settings, for the next start."""
        now = _current_config()
        if now != self.kept_config and _save_config(CONFIG_FILE):
            self.kept_config = now

    def _paste_id(self):
        try:
            number = _discord_id(self.root.clipboard_get())
        except tk.TclError:
            number = ""
        if not number:
            self._help("No ID found", "Copy the Application ID on Discord's page first (17 to 20 digits), then click "
                                      "Paste ID again.")
            return
        settings.ui_discord_id, settings.ui_discord = number, True
        self._looks_changed("ui_discord")
        self._show_page()

    def _looks_changed(self, name):
        if name == "ui_hidden":
            self.hide()
        if name.startswith("ui_"):
            self.list.refresh()
            self.list.save()

    def _corner(self):
        if not self.handle:
            return self.root.winfo_x(), self.root.winfo_y()
        rect = ctypes.wintypes.RECT()
        ctypes.windll.user32.GetWindowRect(self.handle, ctypes.byref(rect))
        return rect.left, rect.top

    def _move(self, event):
        if self.dragged:
            self._drag(event)
        elif self.grip:
            x, y = event.x_root - self.grip[0], event.y_root - self.grip[1]
            if self.handle:     # tkinter would still add the title bar that is gone
                ctypes.windll.user32.SetWindowPos(self.handle, None, x, y, 0, 0, 0x0001 | 0x0004 | 0x0010)
            else:
                self.root.geometry(f"+{x}+{y}")

    def _release(self, _event):
        if self.dragged:
            self._looks_changed(self.dragged[0].name)
        self.dragged = self.grip = None

    def _slider_value(self, what, at):
        slide, x, w = what
        return slide.low + (at - x - 9) / (w - 18) * (slide.high - slide.low)

    def _drag(self, event):
        slide = self.dragged[0]
        self._stop("glide")
        slide.set(self._slider_value(self.dragged, event.x))
        self._show_value(slide)
        if slide.name.startswith("ui_"):
            self.list.restyle()

    def _wheel(self, event):
        kind, what = self._at(event)
        if PAGES[self.page][0] == "Configs":
            before, self.scroll = self.scroll, max(0, min(self.scroll + (-1 if event.delta > 0 else 1),
                                                          len(_config_names()) - self.ROWS))
            if self.scroll != before:
                self._show_page()
            return
        if kind == "slider":
            what[0].pick(self._slider_value(what, event.x))
            what[0].set(what[0].value + (what[0].step if event.delta > 0 else -what[0].step))
            self._show_value(what[0])
            if what[0].name.startswith("ui_"):
                self.list.restyle()
                self.list.save()

    def _leave(self, _event):
        self.mouse = None

    def _hover(self, event):
        kind, what = self._at(event)
        self.mouse = event.x, event.y
        self.c.configure(cursor="hand2" if kind else "")
        key = (kind, what) if kind != "slider" and (kind, what) in self.boxes else None
        if key != self.over:
            for spot, on in ((self.over, False), (key, True)):
                if spot:
                    self._light(spot, on)
                    if spot[0] == "page" and spot[1] != self.page:
                        self._nudge(spot[1], on)
            self.over = key
            if kind == "pin":
                self._help("Module list", "Pin it to see your active modules on top of the game. Size, color and more "
                                          "are on the UI page.")
                self.tip_for = "pin"
        slide = what[0] if kind == "slider" else "pin" if kind == "pin" else None
        if slide is not self.tip_for:
            self.tip_for = slide
            modules = PAGES[self.page][2]
            if _binding:
                pass        # keep the explanation
            elif slide == "pin":
                pass
            elif slide:
                self._help(slide.label, slide.tip)
            elif modules:
                self._about(modules[self.chosen[self.page]])

    # ===== regular work =====
    def _in_front(self):
        return not self.handle or ctypes.windll.user32.GetForegroundWindow() == self.handle.value

    def _flow(self):
        """Everything that keeps moving. Only while this window is in front, and never while playing."""
        if not self._still() and not self.grip and self._in_front():
            self.frame_no += 1
            if self.frame_no % 2:
                self.turn = (self.turn + 1) % 36
                self._set_image(self.logo, self.art.spinner(44, self.turn, SIDE))
            self.c.coords(self.stream, -W + self.frame_no * 2 % W, 1)
            self._set_image(self.status_dot, self.art.pulse(self.status_color, min(16, self.frame_no % 60 // 2), BG))
            self._connect()
            for i, item in enumerate(self.dots):
                self._set_image(item, self.art.dot(_wave(i / 9 - _clock() / 3.5), SIDE))
        self.root.after(33, self._flow)

    def _list_flow(self):
        self.list.flow()
        self.root.after(50 if self._playing() else 33, self._list_flow)

    def _connect(self):
        """The dots in the header drift, and those close to each other or to the mouse are connected."""
        c, left, right = self.c, self.LEFT + 190, W - 244        # next to the status
        for spark in self.sparks:
            spark[0] += spark[2]
            spark[1] += spark[3]
            if not left <= spark[0] <= right:
                spark[0], spark[2] = max(left, min(right, spark[0])), -spark[2]
            if not 12 <= spark[1] <= 66:
                spark[1], spark[3] = max(12, min(66, spark[1])), -spark[3]
            c.coords(spark[4], spark[0], spark[1])
        spots = [(x, y) for x, y, *_ in self.sparks]
        if self.mouse and self.mouse[1] < self.TOP and self.mouse[0] > left:
            spots.append(self.mouse)
        pairs = [(far, a, b) for i, a in enumerate(spots) for b in spots[i + 1:]
                 if (far := math.hypot(a[0] - b[0], a[1] - b[1])) < self.NEAR]
        for line, pair in zip(self.lines, pairs + [None] * len(self.lines)):
            if pair:
                c.coords(line, *pair[1], *pair[2])
                c.itemconfigure(line, state="normal", fill=_mix(LINE_ON, BG, 0.25 + 0.75 * pair[0] / self.NEAR))
            else:
                c.itemconfigure(line, state="hidden")

    def _on_close(self):
        self.stop_flag.set()
        self._keep_config()
        self.list.win.withdraw()
        self.animate("window", 120, lambda share: self.root.attributes("-alpha", 1 - share))
        self.root.after(150, self.root.destroy)

    def _open_logs(self):
        try:
            os.startfile(LOG_DIR)
        except OSError as exc:
            log.warning("Can't open the logs folder: %s", exc)

    def _set_live(self, item, text, color=TEXT):
        """Only touches the window when something really changed."""
        if self.shown.get(item) != (text, color):
            self.shown[item] = text, color
            self.c.itemconfigure(item, text=text, fill=color)

    def _log_settings(self):
        """Puts the slider values in the file, a second after the last change."""
        current = {k: getattr(settings, k) for k in vars(Settings)
                   if not k.startswith(("_", "friend", "ui_"))}
        if current != self.seen_settings:
            self.seen_settings = current
            self.settings_time = _clock()
        elif current != self.logged_settings and _clock() - self.settings_time > 1.0:
            self.logged_settings = current
            self._keep_config()
            log.debug("SETTINGS %s", " ".join(
                f"{k}={v:.2f}" if isinstance(v, float) else f"{k}={v}" for k, v in current.items()))

    def _switch_state(self):
        return _active_modules(), [getattr(settings, name) for name in SWITCH_KEYS.values()], len(_friends), \
            settings.ui_list, settings.ui_header, settings.ui_animations, self.discord.text

    def _tick(self):
        global _mouse_bind
        self._log_settings()
        if _mouse_bind:
            key, _mouse_bind = _mouse_bind, 0
            self._new_key(key)
        switches = self._switch_state()
        if switches != self.seen_switches:      # changed with a key in the game
            self.seen_switches = switches
            if not self.dragged:
                self._show_page()
        self.list.refresh()
        with _lock:
            cs = _phase; cd = _cooldown; am = _airborne_ms
            t = _has_target; act = _active; ig = _in_game
            fresh = _clock() - _last_packet < STALE_AFTER
        states = {0: "Ground", 1: "Crit coming", 2: "Sword not ready", 3: "Crit now"}
        good = lambda yes: GREEN if fresh and yes else TEXT
        self._set_live(self.live["State"], states.get(cs, "?") if fresh else "-", good(cs == 3))
        self._set_live(self.live["Charge"], f"{cd * 100:.0f} %" if fresh else "-", good(cd >= 0.99))
        self._set_live(self.live["In the air"], f"{am} ms" if fresh else "-")
        self._set_live(self.live["Target"], ("Yes" if t else "No") if fresh else "-", good(t))
        if not settings.enabled:
            status, color = "Off", RED
        elif not fresh:
            status, color = "No data from the mod", GREY
        elif not ig:
            status, color = "Paused", ORANGE
        else:
            status, color = ("Fighting", GREEN) if act else ("Ready", BLUE)
        if self.shown.get(self.status) != (status, TEXT):
            self.status_color = color
            self._set_image(self.status_dot, self.art.pulse(color, 16, BG))
        self._set_live(self.status, status)

        drained = 0
        while drained < 20:
            try:
                line = log_queue.get_nowait()
            except queue.Empty:
                break
            self.log_box.configure(state="normal")
            self.log_box.insert("end", line + "\n")
            lines = int(self.log_box.index("end-1c").split(".")[0])
            if lines > 500:
                self.log_box.delete("1.0", "100.0")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
            drained += 1

        self.root.after(50, self._tick)


def main():
    _open_session_log()
    _load_keys()
    _load_config(CONFIG_FILE)
    root = tk.Tk()
    AppGUI(root)
    try:
        root.mainloop()
    finally:
        try:
            ctypes.windll.winmm.timeEndPeriod(1)
        except Exception:
            pass

if __name__ == "__main__":
    main()