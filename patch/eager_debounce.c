/*
 * Replacement debounce for the Lofree Flow 2 stock firmware (QMK-derived, WB32FQ95).
 *
 * The stock firmware calls  debounce(raw, cooked, 6, changed)  from exactly one
 * place (0x080071ba). That routine is QMK's sym_defer_g: one timer for the
 * whole board, which delays presses whenever other keys are moving. This
 * routine is called there instead.
 *
 *   press   -> reported once the key has read "down" on 2 consecutive scans
 *              (one extra scan, ~0.5-1 ms), then that key ignores its contacts for
 *              PRESS_LOCKOUT_MS (absorbs press bounce). A contact shorter than
 *              one scan period can only ever be sampled once, so one-scan
 *              misreads (noise, a column line that hasn't settled) never
 *              become keypresses. Stage 2b; stage 2 pressed on the 1st scan.
 *   release -> reported only after that key has read "open" continuously for
 *              RELEASE_MS (defer, per key); a re-close inside the window
 *              cancels it, so short contact drop-outs never become a
 *              second press
 *
 * Safety:
 *   - State lives in RAM the firmware never touches: the top of ChibiOS'
 *     core heap (the heap grows upwards from 0x200049F0). If the heap
 *     ever grows into it, we hand back to the stock routine for good.
 *   - Hatch: Esc (row 0, col 0) + Left Shift (row 4, col 0) held on the RAW
 *     matrix for HATCH_MS calls reset_keyboard() -> DFU, regardless of
 *     debounce or keymap state.
 *
 * Stage 2b also carries unselect_delay(), a 4-instruction stub that the
 * firmware's matrix_output_unselect_delay() (0x08006FFE) is pointed at, to
 * wait UNSELECT_DELAY_CYCLES instead of the stock 144 cycles (2 us at the
 * firmware's 72 MHz HCLK; QMK's default MATRIX_IO_DELAY is 30 us).
 *
 * Built freestanding; the only things it calls are firmware functions at
 * fixed addresses.
 */
#include <stdbool.h>
#include <stdint.h>

#ifndef RELEASE_MS
#define RELEASE_MS 5
#endif
#ifndef PRESS_LOCKOUT_MS
#define PRESS_LOCKOUT_MS 5
#endif
#define HATCH_MS 2000u
#ifndef UNSELECT_DELAY_CYCLES
#define UNSELECT_DELAY_CYCLES 2160        /* 30 us at 72 MHz */
#endif
_Static_assert(UNSELECT_DELAY_CYCLES > 144 && UNSELECT_DELAY_CYCLES <= 0xFFFF,
               "must be longer than stock and fit a movw");

#define ROWS 6
#define COLS 32                           /* matrix_row_t is uint32_t */

/* Firmware addresses (Thumb bit set on functions). */
typedef uint32_t (*timer_read32_fn)(void);
typedef void (*reset_keyboard_fn)(void);
typedef bool (*debounce_fn)(uint32_t *raw, uint32_t *cooked, uint8_t rows, bool changed);
#define timer_read32   ((timer_read32_fn)0x08009255u)
#define reset_keyboard ((reset_keyboard_fn)0x08005555u)
#define stock_debounce ((debounce_fn)0x080071D9u)
typedef void (*delay_cycles_fn)(uint32_t cycles);
#define fw_delay_cycles ((delay_cycles_fn)0x0800A465u)   /* DWT->CYCCNT busy-wait */

#define MEMCORE_BASEMEM (*(volatile uint32_t *)0x200045A8u) /* ch_memcore.basemem */
#define STATE_ADDR      0x20006E00u
#define STATE_END       0x20006F00u         /* bootloader magic lives at 0x20006FFC */
#define STATE_MAGIC     0xDB0C2B02u         /* new layout in stage 2b */

struct state {
    uint32_t magic;
    uint32_t last_ms;
    uint32_t hatch_start;
    uint8_t  hatch_armed;
    uint8_t  pad[3];
    uint32_t releasing[ROWS];             /* key is inside its release window */
    uint32_t pending[ROWS];               /* key read down on the last scan, press not yet reported */
    uint8_t  remaining[ROWS][COLS];       /* ms left in lockout / release window */
};
_Static_assert(sizeof(struct state) <= STATE_END - STATE_ADDR, "state too big");

#define st ((struct state *)STATE_ADDR)

static void reset_state(uint32_t now) {
    uint32_t *w = (uint32_t *)st;
    for (unsigned i = 0; i < sizeof(struct state) / 4; i++) w[i] = 0;
    st->last_ms = now;
    st->magic   = STATE_MAGIC;
}

__attribute__((section(".text.entry"), used))
bool eager_debounce(uint32_t *raw, uint32_t *cooked, uint8_t rows, bool changed) {
    /* ChibiOS' core allocator only grows upwards and never frees, so once it
       passes STATE_ADDR it stays past it: from then on, never touch our RAM. */
    if (rows != ROWS || MEMCORE_BASEMEM > STATE_ADDR)
        return stock_debounce(raw, cooked, rows, changed);

    uint32_t now = timer_read32();
    /* RAM outside .bss is not cleared at boot: initialise on first use, and
       again if the millisecond timer went backwards (i.e. we rebooted). */
    if (st->magic != STATE_MAGIC || now < st->last_ms) reset_state(now);

    uint32_t elapsed = now - st->last_ms;
    st->last_ms = now;
    if (elapsed > 255) elapsed = 255;

    /* Safety hatch, on the raw matrix. */
    if ((raw[0] & 1u) && (raw[4] & 1u)) {
        if (!st->hatch_armed) {
            st->hatch_armed = 1;
            st->hatch_start = now;
        } else if (now - st->hatch_start >= HATCH_MS) {
            st->hatch_armed = 0;
            reset_keyboard();             /* does not return */
        }
    } else {
        st->hatch_armed = 0;
    }

    bool cooked_changed = false;
    for (unsigned r = 0; r < ROWS; r++) {
        uint32_t raw_r = raw[r], cooked_r = cooked[r], rel = st->releasing[r], pend = st->pending[r];
        for (unsigned c = 0; c < COLS; c++) {
            uint32_t bit = 1u << c;
            uint8_t *left = &st->remaining[r][c];

            if (*left) {
                if (rel & bit) {
                    if (raw_r & bit) {              /* contact came back: not a release */
                        *left = 0;
                        rel &= ~bit;
                        continue;
                    }
                    if (*left > elapsed) { *left -= elapsed; continue; }
                    *left = 0;                      /* open for the whole window */
                    rel &= ~bit;
                    cooked_r &= ~bit;
                    cooked_changed = true;
                    continue;
                }
                /* press lockout */
                if (*left > elapsed) { *left -= elapsed; continue; }
                *left = 0;
                /* lockout over: fall through and look at the key afresh */
            }

            bool down = raw_r & bit, was = cooked_r & bit;
            if (down && !was) {
                if (pend & bit) {                   /* 2nd consecutive scan: press */
                    pend &= ~bit;
                    cooked_r |= bit;
                    cooked_changed = true;
                    *left = PRESS_LOCKOUT_MS;
                } else {
                    pend |= bit;                    /* 1st scan: wait for the next one */
                }
                continue;
            }
            pend &= ~bit;                           /* open on this scan: forget it */
            if (!down && was) {                     /* start deferred release */
                rel |= bit;
                *left = RELEASE_MS;
            }
        }
        cooked[r] = cooked_r;
        st->releasing[r] = rel;
        st->pending[r] = pend;
    }
    return cooked_changed;
}

/* matrix_output_unselect_delay() replacement. The firmware's version at
   0x08006FFE is `movs r0, #144; b.w delay_cycles` (6 bytes). A movw doesn't
   fit there, so the build script rewrites that site to `b.w unselect_delay; nop`,
   and this does the same job with a longer count. delay_cycles (0x0800A464)
   spins until DWT->CYCCNT has advanced by r0 and uses only r0-r3. GCC compiles
   this to a tail call (movw r0,#N; ldr r3,=0x0800A465; bx r3), so lr still
   points at the original caller and delay_cycles returns straight there.
   (A direct b.w to a fixed address won't link: ld refuses branches to
   absolute symbols because it can't tell whether they're ARM or Thumb.) */
__attribute__((section(".text.unselect_delay"), used))
void unselect_delay(void) {
    fw_delay_cycles(UNSELECT_DELAY_CYCLES);
}
