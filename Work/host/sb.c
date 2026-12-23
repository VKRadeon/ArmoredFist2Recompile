/*
 * sb.c - a Sound Blaster 16 on the bus, for a program that drives the card itself (Armored Fist
 * 2's own sound code) or through drivers lifted with it: the DSP's 8- and 16-bit DMA playback
 * (DSP 4.05), the 8237 DMA controller's channels 0-3 and the second controller's 4-7 (16-bit
 * channel 5, which the card's 16-bit DMA uses), the card's interrupt, the mixer, the MPU-401
 * (mpu.c) at 330h, and the FM chip at 388h-38Bh, base+0..3 and base+8..9 (opl3.cpp's OPL3,
 * which takes an OPL2's writes as one does). Opt-in: a host links sb.c, mpu.c, opl3.cpp and
 * ymfm, opens the mixer (audio_init) and calls sb_init(0x220, 7, 1, 5). dos32 then hands the
 * card's ports here, with the DMA controllers' and the page registers' (dos32_port_in,
 * dos32_port_out), and the card's interrupt is raised on the guest thread (dos32_on_poll,
 * dos32_irq).
 *
 * The card plays as the mixer pulls it. One generator voice (audio_play_gen) reads the DMA
 * channel at the DSP's rate and runs the FM chip at its own, both taken to the output's rate
 * by linear interpolation. A block ends when the mixer has taken its last byte (or word, for
 * a 16-bit transfer); the program's handler sees the interrupt at its next poll. FM writes
 * keep their timing within a block: each is stamped with the clock and played at its place
 * between two mixes, a block late.
 *
 * ponytail: an FM timer reads as expired as soon as it is started: detection code waits
 * ~80 us in a loop of port reads, which takes no time here. No timer interrupts (a
 * Sound Blaster never wired them). Not here: recording and ADPCM. The mixer's levels are
 * applied -- the SB16's Master, Voice and MIDI/FM (5-bit, 2 dB a step) or a Pro's nibbles --
 * and the digital path has an amplifier of its own, so that speech, shots and a video's
 * sound come out over the music.
 */
#include "compat.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "dos32.h"
#include "audio.h"
#include "opl3.h"
#include "mpu.h"
#include "sb.h"

static CRITICAL_SECTION lock;
static int base = 0x220, irq_line = 7, dma_ch = 1, dma16_ch = 5;
static int trace;                                        /* SB_LOG=1: what the program asks of the card */
static unsigned fm_writes;
static uint32_t blocks_raised, blocks_taken, blocks_nohandler;   /* the card's interrupts */
static void (*next_poll)(void);

static double clock_s(void) {
    static LARGE_INTEGER f;
    LARGE_INTEGER t;
    if (!f.QuadPart) QueryPerformanceFrequency(&f);
    QueryPerformanceCounter(&t);
    return (double)t.QuadPart / (double)f.QuadPart;
}

/* ---- the 8237: channels 0-3, and the second controller's 4-7 (the SB16's 16-bit DMA) ------ */
typedef struct { uint16_t base_addr, addr, base_count, count; uint8_t page, mode, masked, tc; } dmach_t;
static dmach_t ch[8];
static int flip, flip2;                                  /* the low/high byte flip-flops */
static const uint8_t page_port[8] = { 0x87, 0x83, 0x81, 0x82, 0x8F, 0x8B, 0x89, 0x8A };

/* The next byte channel c reads from memory for the card, or -1 when it is masked. In DOS
 * memory, physical addresses are the program's linear ones. */
static int dma_read(int c) {
    dmach_t* d = &ch[c];
    if (d->masked) return -1;
    int v = *dos32_mem((uint32_t)d->page << 16 | d->addr);
    d->addr = (uint16_t)(d->addr + ((d->mode & 0x20) ? -1 : 1));
    if (d->count-- == 0) {                               /* the terminal count */
        d->tc = 1;
        if (d->mode & 0x10) { d->addr = d->base_addr; d->count = d->base_count; }   /* auto-init */
        else d->masked = 1;
    }
    return v;
}

/* The next word of a 16-bit channel: its address counts words and so does its count, while
 * the page register holds bits 16-23 of the byte address -- the SB16's channel 5, page 8Bh,
 * exactly as a driver programs it. */
static int dma_read16(int c) {
    dmach_t* d = &ch[c];
    if (d->masked) return -1;
    int v = *(const uint16_t*)dos32_mem((uint32_t)d->page << 16 | (uint32_t)d->addr << 1);
    d->addr = (uint16_t)(d->addr + ((d->mode & 0x20) ? -1 : 1));
    if (d->count-- == 0) {
        d->tc = 1;
        if (d->mode & 0x10) { d->addr = d->base_addr; d->count = d->base_count; }
        else d->masked = 1;
    }
    return v;
}

static int dma_port(uint32_t p) {
    if (p <= 0x0F) return 1;
    if (p >= 0xC0 && p <= 0xDF) return 1;
    for (int c = 0; c < 8; c++) if (p == page_port[c]) return 1;
    return 0;
}

static uint8_t dma_in(uint32_t p) {
    if (p < 8) {                                         /* current address or count, low then high */
        dmach_t* d = &ch[p >> 1];
        uint16_t v = (p & 1) ? d->count : d->addr;
        flip ^= 1;
        return (uint8_t)(flip ? v : v >> 8);
    }
    if (p >= 0xC0 && p <= 0xCF) {                        /* the second controller's, as 00h-0Fh */
        uint32_t l = p - 0xC0;
        dmach_t* d = &ch[4 + (l >> 2)];
        uint16_t v = (l & 2) ? d->count : d->addr;
        flip2 ^= 1;
        return (uint8_t)(flip2 ? v : v >> 8);
    }
    if (p == 8 || p == 0xD0) {                            /* status: terminal counts, read once */
        int first = p == 8 ? 0 : 4, last = p == 8 ? 4 : 8;
        uint8_t v = 0;
        for (int c = first; c < last; c++) { v |= (uint8_t)(ch[c].tc << (c - first)); ch[c].tc = 0; }
        return v;
    }
    for (int c = 0; c < 8; c++) if (p == page_port[c]) return ch[c].page;
    return 0xFF;
}

static void dma_out(uint32_t p, uint8_t v) {
    if (p < 8) {
        dmach_t* d = &ch[p >> 1];
        uint16_t* r = (p & 1) ? &d->base_count : &d->base_addr;
        *r = flip ? (uint16_t)((*r & 0x00FF) | v << 8) : (uint16_t)((*r & 0xFF00) | v);
        flip ^= 1;
        if (p & 1) d->count = d->base_count; else d->addr = d->base_addr;
        return;
    }
    if (p >= 0xC0 && p <= 0xCF) {
        uint32_t l = p - 0xC0;
        dmach_t* d = &ch[4 + (l >> 2)];
        uint16_t* r = (l & 2) ? &d->base_count : &d->base_addr;
        *r = flip2 ? (uint16_t)((*r & 0x00FF) | v << 8) : (uint16_t)((*r & 0xFF00) | v);
        flip2 ^= 1;
        if (l & 2) d->count = d->base_count; else d->addr = d->base_addr;
        return;
    }
    switch (p) {
    case 0x0A: ch[v & 3].masked = (v >> 2) & 1; return;
    case 0x0B: ch[v & 3].mode = v; return;
    case 0x0C: flip = flip2 = 0; return;
    case 0x0D: flip = flip2 = 0; for (int c = 0; c < 4; c++) ch[c].masked = 1; return;   /* master clear */
    case 0x0E: for (int c = 0; c < 4; c++) ch[c].masked = 0; return;
    case 0x0F: for (int c = 0; c < 4; c++) ch[c].masked = (v >> c) & 1; return;
    case 0xD4: ch[4 + (v & 3)].masked = (v >> 2) & 1; return;
    case 0xD6: ch[4 + (v & 3)].mode = v; return;
    case 0xD8: flip2 = 0; return;
    case 0xDA: flip2 = 0; for (int c = 4; c < 8; c++) ch[c].masked = 1; return;         /* master clear */
    case 0xDC: for (int c = 4; c < 8; c++) ch[c].masked = 0; return;                     /* clear mask */
    case 0xDE: case 0xDF:
        for (int c = 4; c < 8; c++) ch[c].masked = (v >> (c - 4)) & 1; return;           /* write mask */
    }
    for (int c = 0; c < 8; c++) if (p == page_port[c]) ch[c].page = v;
}
/* ---- the DSP ------------------------------------------------------------------------------ */

enum { IDLE, SINGLE, AUTO, SILENCE };
static struct {
    int resetting;
    uint8_t q[64], last;                                 /* what it has for the program to read */
    int qr, qw;
    uint8_t cmd, arg[3];                                 /* a command, and its arguments as they come */
    int need, got;
    int rate;                                            /* samples a second: 40h's or 41h's */
    uint32_t block;                                      /* 48h: the auto-init and high-speed block */
    int speaker, test;
    int mode, stop_after, paused, is_signed, stereo;
    int use16;                                           /* this transfer is a 16-bit one */
    uint32_t left;                                       /* bytes (words for a 16-bit transfer) to play */
    uint32_t len;                                        /* the block's length */
    double pos;                                          /* between prev and cur, 0..1 */
    int prev[2], cur[2];
    volatile LONG irq;                                   /* a block ended: raise the interrupt */
    int irq_src;                                         /* 1: the 8-bit block ended, 2: the 16-bit one */
    int mix_sb16;                                        /* the mixer's 30h-3Fh levels are in use */
    uint8_t mix_idx, mix[256];
} dsp;

static void reply(uint8_t v) { dsp.q[dsp.qw++ & 63] = v; }

/* The digital path's level. What a program's own mixer leaves in the buffer is
 * its idea of the mix, and this one's runs about 30 dB under the card's full
 * scale (82h..85h around 80h in AF2's window, with speech and gunshots in it)
 * while the FM chip plays at its own. An 8-bit stream gets an amplifier whose
 * level follows the peak it has had lately -- down at once, so a loud burst is
 * never clipped, and up over a second, so a quiet mix comes up to be heard --
 * and the FM chip is a little down (FM_TRIM) and through the mixer's FM/MIDI
 * level: the music is what plays under it.
 *
 * A 16-bit stream gets a fixed lift (PCM_GAIN16) and no automatic one. It
 * arrives at about a sixteenth of full scale (+/-800..1900 of 32768), so it
 * needs a lift, but not one that follows the peak: AF2's idle engine is the
 * loudest thing in its 16-bit stream and the announcer and the shots come in
 * quieter, so an amplifier chasing the peak turns the idle up 16 times and
 * slams shut the moment a voice or a gun arrives -- which is why the speech,
 * the shots and a video's sound were inaudible under a roaring engine. A
 * fixed lift keeps the balance the game was mixed with; the limiter
 * (soft_limit) catches what it pushes at the knee.
 *
 * How much: at 4.5 the idle engine sat on the limiter's knee the whole time,
 * and what the game had mixed under it -- the voices, the shots, a cutscene's
 * sound -- was flattened there with it (they arrive three to four times
 * quieter, so a mix already at the knee has nowhere to put them). 3.0 keeps
 * the lift the quiet stream needs and leaves the limiter the headroom those
 * quieter things come through in. */
#define PCM_TARGET   24000.0             /* where a quiet 8-bit mix is lifted to */
#define FM_TRIM      0.62                /* the music, some 4 dB under the card's own */
#define PCM_GAIN16   1.0                 /* a 16-bit stream's lift, fixed */
static double dsp_peak, dsp_gain = 1.0;

/* A mixer level register: a nibble a channel, 0 full scale and each step up
 * some 3 dB down (a Sound Blaster Pro's mixer), 15 nearly silent. A register
 * the program never wrote reads 0, which is full -- as the card's reset left
 * it. */
static double mix_level(uint8_t reg, int right) {
    int n = right ? (reg & 15) : (reg >> 4);
    double f = 1.0;
    if (n > 7) n = 7;                    /* a Sound Blaster Pro's seven steps */
    while (n-- > 0) f *= 0.707945784;    /* 10^(-3/20) */
    return f;
}

/* The SB16's levels: a 5-bit level in the register's top bits, F8h the loudest and 2 dB
 * a step down (00h some 62 dB down), which is where the card's mixer reset leaves them. */
static double mix_level16(uint8_t reg) {
    int n = (reg >> 3) & 31;
    double f = 1.0;
    for (; n < 31; n++) f *= 0.8912509381337456;         /* 10^(-2/20) */
    return f;
}
/* The sum, kept in range without squaring a loud moment off: below the knee it
 * is as it is, above it the excess is taken toward full scale (at the knee the
 * two meet with the same slope), so two sources at once compress instead of
 * clipping. */
static int soft_limit(int s) {
    const int64_t knee = 26000, room = 32767 - knee;
    int64_t a = s < 0 ? -(int64_t)s : s;
    if (a > knee) a = knee + room * (a - knee) / (a - knee + room);
    if (a > 32767) a = 32767;
    return (int)(s < 0 ? -a : a);
}

/* The next unit of the transfer (a byte, or a word for a 16-bit one) taken from the DMA
 * channel, or -1 when the channel is masked: the mixer's side of the card. */
static int next_raw(void) {
    if (dsp.mode == SILENCE) return dsp.use16 ? 0x8000 : 0x80;
    return dsp.use16 ? dma_read16(dma16_ch) : dma_read(dma_ch);
}

static void start(int mode, uint32_t len, int is_signed, int stereo, int is16) {
    dsp.mode = mode; dsp.len = dsp.left = len ? len : 1; dsp.stop_after = 0; dsp.paused = 0;
    dsp.is_signed = is_signed; dsp.stereo = stereo; dsp.use16 = is16;
    /* A 16-bit transfer turns the output stage on by itself: its driver need not send D1h
       (Enable Speaker) before the SB16's B0h-BFh commands, and AF2's leaves it out. */
    if (is16) dsp.speaker = 1;
    /* A block shorter than 2 ms ends at once: a driver finding its IRQ plays a byte and waits
       less than the mixer takes to come round (DACBLAST.DRV: 2048 turns of a loop). */
    if (mode == SINGLE && dsp.rate > 0 && dsp.len * 500u < (uint32_t)dsp.rate) {
        while (dsp.left && next_raw() >= 0) dsp.left--;
        dsp.mode = IDLE; dsp.irq = 1; dsp.irq_src = is16 ? 2 : 1; blocks_raised++;
    }
}
static uint8_t seen[32];                                 /* the DSP commands the driver has asked for */
static uint8_t mix_seen[256];                            /* the mixer registers it has written */

static void run(void) {
    uint32_t n = (uint32_t)dsp.arg[0] | (uint32_t)dsp.arg[1] << 8;
    /* Each command the driver asks the card, the first time it asks it: the shortest account
     * of what it wants (and of the DMA it has set up) that a run's record can hold. */
    int first = !(seen[dsp.cmd >> 3] & (1 << (dsp.cmd & 7)));
    seen[dsp.cmd >> 3] |= (uint8_t)(1 << (dsp.cmd & 7));
    if (trace || first) dos32_logf("[sb] DSP %02X %02X %02X %02X%s: rate %d, block %u; DMA %d at %05X, count %u, mode %02X%s; 16-bit DMA %d at %05X, count %u, mode %02X%s\n",
                       dsp.cmd, dsp.arg[0], dsp.arg[1], dsp.arg[2], first ? " (first)" : "", dsp.rate, dsp.block, dma_ch,
                       (unsigned)ch[dma_ch].page << 16 | ch[dma_ch].base_addr, (unsigned)ch[dma_ch].base_count,
                       ch[dma_ch].mode, ch[dma_ch].masked ? ", masked" : "",
                       dma16_ch, (unsigned)ch[dma16_ch].page << 16 | (unsigned)ch[dma16_ch].base_addr << 1,
                       (unsigned)ch[dma16_ch].base_count, ch[dma16_ch].mode, ch[dma16_ch].masked ? ", masked" : "");
    switch (dsp.cmd) {
    case 0x14: case 0x91: start(SINGLE, dsp.cmd == 0x14 ? n + 1 : dsp.block + 1, 0, (dsp.mix[0x0E] >> 1) & 1, 0); break;
    case 0x1C: case 0x90: {
        /* The length of these is the DMA channel's, not a 48h block the driver may never have
           set: its count (one less than the bytes) is where the card's interrupt comes. */
        uint32_t blk = dsp.block ? dsp.block + 1 : (uint32_t)ch[dma_ch].base_count + 1;
        start(AUTO, blk, 0, (dsp.mix[0x0E] >> 1) & 1, 0);
        break;
    }
    case 0x20: reply(0x80); break;                       /* direct input: silence */
    case 0x37: reply(0x00); break;                       /* MIDI input: nothing comes in */
    case 0x38: mpu_send(dsp.arg[0]); break;              /* MIDI output: the same synth as 330h */
    case 0x40: dsp.rate = 1000000 / (256 - dsp.arg[0]); break;
    case 0x41: case 0x42: dsp.rate = dsp.arg[0] << 8 | dsp.arg[1]; break;
    case 0x48: dsp.block = n; break;
    case 0x80: start(SILENCE, n + 1, 0, 0, 0); break;
    case 0xD0: case 0xD5: dsp.paused = 1; break;         /* pause 8-bit, 16-bit DMA */
    case 0xD1: dsp.speaker = 1; break;
    case 0xD3: dsp.speaker = 0; break;
    case 0xD4: case 0xD6: dsp.paused = 0; break;         /* continue 8-bit, 16-bit DMA */
    case 0xD8: reply(dsp.speaker ? 0xFF : 0x00); break;  /* the speaker's status */
    case 0xD9: case 0xDA: dsp.stop_after = 1; break;     /* exit 16-bit, 8-bit auto-init */
    case 0xE0: reply((uint8_t)~dsp.arg[0]); break;
    case 0xE1: reply(4); reply(5); break;                /* DSP 4.05: a Sound Blaster 16 */
    case 0xE3: for (const char* s = "COPYRIGHT (C) CREATIVE TECHNOLOGY LTD, 1992."; ; s++) { reply((uint8_t)*s); if (!*s) break; } break;
    case 0xE4: dsp.test = dsp.arg[0]; break;
    case 0xE8: reply((uint8_t)dsp.test); break;
    case 0xF2: dsp.irq = 1; break;                       /* the program finding its interrupt */
    case 0xF8: reply(0); break;
    default:
        /* The SB16's own commands, B0h-BFh for 16-bit and C0h-CFh for 8-bit: the format
           (bit 5 stereo, bit 4 signed), then the length in words (16-bit) or bytes, the
           block's length less one. B8h-BFh and C8h-CFh are the input's. A driver that
           never sends D1h still gets its sound: these commands switch the output on. */
        if (dsp.cmd >= 0xB0 && dsp.cmd <= 0xCF) dsp.speaker = 1;
        if (dsp.cmd >= 0xB0 && dsp.cmd <= 0xB7) {
            n = (uint32_t)dsp.arg[1] | (uint32_t)dsp.arg[2] << 8;
            start(dsp.cmd & 4 ? AUTO : SINGLE, n + 1, (dsp.arg[0] >> 4) & 1, (dsp.arg[0] >> 5) & 1, 1);
        } else if (dsp.cmd >= 0xC0 && dsp.cmd <= 0xC7) {
            n = (uint32_t)dsp.arg[1] | (uint32_t)dsp.arg[2] << 8;
            start(dsp.cmd & 4 ? AUTO : SINGLE, n + 1, (dsp.arg[0] >> 4) & 1, (dsp.arg[0] >> 5) & 1, 0);
        }
        break;
    }
}
static int args(uint8_t c) {
    switch (c) {
    case 0x10: case 0x38: case 0x40: case 0xE0: case 0xE2: case 0xE4: return 1;
    case 0x14: case 0x16: case 0x17: case 0x24: case 0x41: case 0x42: case 0x48: case 0x74: case 0x75:
    case 0x76: case 0x77: case 0x80: return 2;
    }
    return c >= 0xB0 && c <= 0xCF ? 3 : 0;
}

static void dsp_write(uint8_t v) {
    if (dsp.need) {
        dsp.arg[dsp.got++] = v;
        if (--dsp.need == 0) run();
        return;
    }
    dsp.cmd = v; dsp.got = 0;
    if (!(dsp.need = args(v))) run();
}

static void dsp_reset(void) {
    dsp.mode = IDLE; dsp.paused = 0; dsp.need = 0; dsp.speaker = 0; dsp.irq = 0;
    dsp.use16 = 0; dsp.irq_src = 0;
    dsp.qr = dsp.qw = 0;
    reply(0xAA);
}

/* The next frame of the transfer into cur[], on the mixer's thread. */
static void fetch(void) {
    dsp.prev[0] = dsp.cur[0]; dsp.prev[1] = dsp.cur[1];
    for (int c = 0; c <= dsp.stereo; c++) {
        int v = next_raw();
        if (v < 0) v = dsp.use16 ? 0x8000 : (dsp.is_signed ? 0 : 0x80);   /* the channel is masked: nothing */
        /* 8-bit PCM is centred before it is taken to full scale: unsigned on
           80h, the stream's silence, so a quiet mix carries no DC offset (a
           treble click on every block); signed on 0. A 16-bit one is already
           at full scale, centred on 0 (signed) or 8000h (unsigned). */
        dsp.cur[c] = dsp.use16 ? (dsp.is_signed ? (int)(int16_t)v : (int)v - 0x8000)
                               : (dsp.is_signed ? (int)(int8_t)v : (int)v - 0x80) * 256;
        { int a = dsp.cur[c] < 0 ? -dsp.cur[c] : dsp.cur[c]; if (a > dsp_peak) dsp_peak = a; }
        if (dsp.left && --dsp.left == 0) {
            dsp.irq = 1; dsp.irq_src = dsp.use16 ? 2 : 1; blocks_raised++;
            if (dsp.mode == AUTO && !dsp.stop_after) dsp.left = dsp.len;
            else { dsp.mode = IDLE; break; }
        }
    }
    if (!dsp.stereo) dsp.cur[1] = dsp.cur[0];
}

/* ---- the FM chip -------------------------------------------------------------------------- */

static struct { int index[2]; uint8_t status, masks; } fm;
static struct { double t; uint16_t reg; uint8_t v; } wq[8192];
static int wq_r, wq_w;
static int fm_rate, fm_a[2], fm_b[2];
static uint32_t fm_phase;
static double mixed_at;

static uint8_t fm_status(void) { return fm.status; }

static void fm_write(int bank, uint8_t v) {
    int reg = bank << 8 | fm.index[bank];
    fm_writes++;
    if (trace > 1) dos32_logf("[sb] FM %03X=%02X\n", reg, v);
    if (reg == 0x004) {                                  /* the timers' control */
        if (v & 0x80) fm.status = 0;                     /* reset the flags */
        else {
            fm.masks = v & 0x60;
            if ((v & 1) && !(v & 0x40)) fm.status |= 0xC0;   /* timer 1 started: expired (above) */
            if ((v & 2) && !(v & 0x20)) fm.status |= 0xA0;
        }
    }
    if (wq_w - wq_r < (int)(sizeof wq / sizeof wq[0])) {
        int k = wq_w++ & (int)(sizeof wq / sizeof wq[0] - 1);
        wq[k].t = clock_s(); wq[k].reg = (uint16_t)reg; wq[k].v = v;
    }
}
/* ---- the card's voice --------------------------------------------------------------------- */

static void render(int16_t* out, int frames, void* user) {
    int orate = audio_rate();
    double now = clock_s(), from = mixed_at > now - 0.5 ? mixed_at : now - (double)frames / orate;
    (void)user;
    EnterCriticalSection(&lock);
    /* the card's mixer, as it stands for this block: the FM chip through its
       FM/MIDI level, the digital path through Voice, both through Master. The
       levels are the SB16's own (30h-35h, 2 dB a step, F8h full) when the
       program has set those, else a Pro's nibbles. */
    double fm_gain[2], dig_gain[2];
    for (int c = 0; c < 2; c++) {
        double m, v, f;
        if (dsp.mix_sb16) {
            m = mix_level16(dsp.mix[0x30 + c]);
            v = mix_level16(dsp.mix[0x32 + c]);
            f = mix_level16(dsp.mix[0x34 + c]);
        } else {
            m = mix_level(dsp.mix[0x22], c);
            v = mix_level(dsp.mix[0x04], c);
            f = mix_level(dsp.mix[0x26], c);
        }
        fm_gain[c] = m * f * FM_TRIM;
        dig_gain[c] = m * v;
    }
    for (int f = 0; f < frames; f++) {
        double t = from + (now - from) * (f + 1) / frames;
        while (wq_r < wq_w && wq[wq_r & (int)(sizeof wq / sizeof wq[0] - 1)].t <= t) {
            int k = wq_r++ & (int)(sizeof wq / sizeof wq[0] - 1);
            opl3_write(wq[k].reg, wq[k].v);
        }
        for (fm_phase += (uint32_t)fm_rate; fm_phase >= (uint32_t)orate; fm_phase -= (uint32_t)orate) {
            fm_a[0] = fm_b[0]; fm_a[1] = fm_b[1];
            opl3_frame(&fm_b[0], &fm_b[1]);
        }
        int s[2];
        for (int c = 0; c < 2; c++)
            s[c] = (int)((fm_a[c] + (int)((int64_t)(fm_b[c] - fm_a[c]) * fm_phase / orate)) * fm_gain[c]);
        if (dsp.mode != IDLE && !dsp.paused && dsp.rate > 0) {
            /* A 16-bit transfer's rate is frames (left-right pairs) a second -- the SB16
               counts stereo frames -- while an 8-bit one, as a Pro's, is bytes, so a
               stereo 8-bit stream advances half as many frames. Halving a 16-bit one
               as well played AF2's speech and shots at half speed, an octave low. */
            for (dsp.pos += (double)dsp.rate / (dsp.stereo && !dsp.use16 ? 2 : 1) / orate; dsp.pos >= 1.0; dsp.pos -= 1.0) fetch();
            /* The level: an 8-bit mix driven through the program's own mixer sits
               some 30 dB down, so it is lifted near full scale (down in a few ms,
               up over a second, below the noise floor left alone). A 16-bit
               stream gets a fixed lift instead: an automatic one followed AF2's
               idle engine up 16 times and shut the moment the announcer or a gun
               arrived, swallowing them (see PCM_GAIN16 above). */
            dsp_peak *= 0.99996;                    /* the peak's memory: about a second */
            double gain = 1.0;
            if (dsp.use16) gain = PCM_GAIN16;
            else {
                double want = dsp_peak > 512.0 ? PCM_TARGET / dsp_peak : 1.0;
                if (want > 20.0) want = 20.0;
                if (want < 1.0) want = 1.0;
                dsp_gain += (want - dsp_gain) * 0.0015; /* ~15 ms: fast enough not to clip */
                gain = dsp_gain;
            }
            if (dsp.speaker || dsp.use16)       /* a 16-bit transfer plays without D1h */
                for (int c = 0; c < 2; c++) {
                    int pcm = dsp.prev[c] + (int)((dsp.cur[c] - dsp.prev[c]) * dsp.pos);
                    s[c] += (int)(pcm * gain * dig_gain[c]);
                }
        }
        for (int c = 0; c < 2; c++) out[f * 2 + c] = (int16_t)soft_limit(s[c]);
    }
    mixed_at = now;
    LeaveCriticalSection(&lock);
}
/* The card's interrupt, on the guest thread: once a block has ended, until it is taken. */
static void take_irq(void) {
    if (dsp.irq) {
        int r = dos32_irq(irq_line);
        if (trace && r) dos32_logf("[sb] IRQ %d: %s\n", irq_line, r > 0 ? "taken" : "no handler");
        if (r > 0) dsp.irq = 0;
        if (r > 0) blocks_taken++; else if (r < 0) blocks_nohandler++;
    }
}

static void poll(void) {
    take_irq();
    if (trace) {
        static double last;
        double t = clock_s();
        /* Once a second, the whole card: a run's record of what it plays, and
           whether the transfer is being refilled (the DMA window's contents). */
        if (t - last >= 1.0) { char line[1024]; sb_state(line, sizeof line); dos32_logf("[sb] %s\n", line); last = t; }
    }
    if (next_poll) next_poll();
}

/* ---- the ports ---------------------------------------------------------------------------- */

/* The mixer's 80h/81h bitmaps: which interrupt and which DMA channels the card answers on. */
static uint8_t irq_bit(int irq) {
    return (uint8_t)(irq == 2 ? 0x01 : irq == 5 ? 0x02 : irq == 7 ? 0x04 : irq == 10 ? 0x08 : 0x00);
}
static uint8_t dma_bit(int c) { return (uint8_t)(c == 0 ? 0x01 : c == 1 ? 0x02 : c == 3 ? 0x08 : 0x00); }
static uint8_t dma16_bit(int c) { return (uint8_t)(c == 5 ? 0x10 : c == 6 ? 0x20 : c == 7 ? 0x40 : 0x00); }

/* A write to the SB16's mixer: 30h-3Fh the levels (2 dB a step, F8h full), 80h and 81h the
 * interrupt and the DMA channels it answers on, 83h the interrupt's mask; 00h resets it, the
 * levels back to F8h. 82h is the interrupt's status, and reads back made up. */
static void mix_write(uint8_t idx, uint8_t v) {
    if (idx == 0x00) {                                   /* the mixer's reset */
        memset(dsp.mix, 0, sizeof dsp.mix);
        for (int i = 0x30; i <= 0x3F; i++) dsp.mix[i] = 0xF8;
        dsp.mix[0x80] = irq_bit(irq_line);
        dsp.mix[0x81] = (uint8_t)(dma_bit(dma_ch) | dma16_bit(dma16_ch));
        dsp.mix_sb16 = 1;
        return;
    }
    if (idx == 0x80) {
        if (v & 1) irq_line = 2;
        else if (v & 2) irq_line = 5;
        else if (v & 4) irq_line = 7;
        else if (v & 8) irq_line = 10;
        dsp.mix[0x80] = v;
        return;
    }
    if (idx == 0x81) {
        if (v & 1) dma_ch = 0; else if (v & 2) dma_ch = 1; else if (v & 8) dma_ch = 3;
        if (v & 0x10) dma16_ch = 5; else if (v & 0x20) dma16_ch = 6; else if (v & 0x40) dma16_ch = 7;
        dsp.mix[0x81] = v;
        return;
    }
    if (idx >= 0x30 && idx <= 0x3F) dsp.mix_sb16 = 1;
    dsp.mix[idx] = v;
}
static int port_in(uint32_t p, uint8_t* v) {
    int r = 1, logmix = 0;
    uint8_t mixv = 0;
    uint8_t mixi = dsp.mix_idx;
    if (mpu_port_in(p, v)) return 1;                     /* the MPU-401 is its own chip, off the lock */
    EnterCriticalSection(&lock);
    if (dma_port(p)) *v = dma_in(p);
    else if (p == 0x388 || p == 0x38A || p == (uint32_t)base || p == (uint32_t)base + 2 || p == (uint32_t)base + 8)
        *v = fm_status();
    else if (p == (uint32_t)base + 0x0A) { if (dsp.qr != dsp.qw) dsp.last = dsp.q[dsp.qr++ & 63]; *v = dsp.last; }
    else if (p == (uint32_t)base + 0x0C) *v = 0x7F;      /* ready for a command */
    else if (p == (uint32_t)base + 0x0E) {
        /* ready, with data when there is some -- and reading it acknowledges the interrupt,
           as the card's does (the program's handler reads it first thing) */
        *v = (uint8_t)((dsp.qr != dsp.qw ? 0x80 : 0) | 0x7F);
        dsp.irq = 0; dsp.irq_src = 0;
    }
    else if (p == (uint32_t)base + 0x0F) *v = 0xFF;
    else if (p == (uint32_t)base + 0x05) {
        /* the mixer: 82h the interrupt's status (which block ended), the others what they were
           given -- the levels at F8h (full) after a reset, as a card's */
        *v = dsp.mix_idx == 0x82 ? (uint8_t)(0x20 | dsp.irq_src) : dsp.mix[dsp.mix_idx];
        mixv = *v;
        logmix = 1;                                      /* logged below, off the card's lock */
    }
    else if (p >= (uint32_t)base && p <= (uint32_t)base + 0x0F) *v = 0xFF;
    else r = 0;
    LeaveCriticalSection(&lock);
    if (logmix && trace) dos32_logf("[sb] mixer %02X -> %02X\n", mixi, mixv);
    return r;
}

static int port_out(uint32_t p, uint8_t v) {
    int r = 1, logmix = 0, mixfirst = 0;
    uint8_t mixi = 0, mixv = 0;
    if (mpu_port_out(p, v)) return 1;
    EnterCriticalSection(&lock);
    if (dma_port(p)) dma_out(p, v);
    else if (p == 0x388 || p == (uint32_t)base || p == (uint32_t)base + 8) fm.index[0] = v;
    else if (p == 0x389 || p == (uint32_t)base + 1 || p == (uint32_t)base + 9) fm_write(0, v);
    else if (p == 0x38A || p == (uint32_t)base + 2) fm.index[1] = v;
    else if (p == 0x38B || p == (uint32_t)base + 3) fm_write(1, v);
    else if (p == (uint32_t)base + 0x06) {
        if (v & 1) dsp.resetting = 1;
        else if (dsp.resetting) { dsp.resetting = 0; dsp_reset(); }
    }
    else if (p == (uint32_t)base + 0x0C) dsp_write(v);
    else if (p == (uint32_t)base + 0x04) dsp.mix_idx = v;
    else if (p == (uint32_t)base + 0x05) {
        /* The mixer: kept, and Master, Voice and FM/MIDI applied by the voice (the SB16's
           levels, 2 dB a step, or a Pro's nibbles); recorded the first time each register is
           written -- a digital sample that is silent while the FM chip is heard is often a
           voice or master volume the program set (or asked for and never got). */
        mixfirst = !mix_seen[dsp.mix_idx];
        mix_seen[dsp.mix_idx] = 1;
        mix_write(dsp.mix_idx, v);
        mixi = dsp.mix_idx; mixv = v; logmix = 1;
    }
    else if (!(p >= (uint32_t)base && p <= (uint32_t)base + 0x0F)) r = 0;
    LeaveCriticalSection(&lock);
    if (logmix && (trace || mixfirst))
        dos32_logf("[sb] mixer %02X = %02X%s\n", mixi, mixv, mixfirst ? " (first)" : "");
    /* F2h's interrupt comes at once, as the card's does: a driver finding its IRQ hooks the
       candidates, sends it, waits a moment and puts the vectors back (DACBLAST.DRV) */
    if (p == (uint32_t)base + 0x0C) take_irq();
    return r;
}
void sb_init(int port, int irq, int dma, int dma16) {
    base = port; irq_line = irq; dma_ch = dma & 3; dma16_ch = dma16 >= 5 && dma16 <= 7 ? dma16 : 5;
    trace = getenv("SB_LOG") && atoi(getenv("SB_LOG"));
    InitializeCriticalSection(&lock);
    for (int c = 0; c < 8; c++) ch[c].masked = 1;
    for (int i = 0x30; i <= 0x3F; i++) dsp.mix[i] = 0xF8;   /* the SB16's mixer after a reset */
    dsp.mix[0x80] = irq_bit(irq_line);
    dsp.mix[0x81] = (uint8_t)(dma_bit(dma_ch) | dma16_bit(dma16_ch));
    fm_rate = opl3_init();
    dsp_reset();
    dsp.qr = dsp.qw;                                     /* nothing to read until the program resets it */
    mpu_init(0x330);
    dos32_port_in = port_in;
    dos32_port_out = port_out;
    next_poll = dos32_on_poll;
    dos32_on_poll = poll;
    audio_play_gen(render, NULL, 127);
    dos32_logf("[sb] Sound Blaster 16 at %Xh, IRQ %d, DMA %d/%d; DSP 4.05; FM on an emulated OPL3\n",
               port, irq, dma_ch, dma16_ch);
}

/* What the card is doing, in one line, for a run's record: whether the DSP is
 * playing at all, at which rate, how far into its block, and where the DMA
 * channel points. The three things a silent sample comes down to. */
void sb_state(char* out, size_t n) {
    static const char* const mode_name[4] = { "idle", "single", "auto", "silence" };
    int dch = dsp.use16 ? dma16_ch : dma_ch;
    const dmach_t* d = &ch[dch];
    if (!out || !n) return;
    /* The window the card reads, as the program left it: four bytes, and how
       many of its bytes are not silence (00h, or 80h unsigned). A transfer whose
       window is silent is a program that never filled it. */
    unsigned pa = dsp.use16 ? (((unsigned)d->page << 16) | (unsigned)d->addr << 1)
                            : (((unsigned)d->page << 16) | d->addr);
    unsigned span = dsp.use16 ? (d->count + 1u) * 2 : d->count + 1u, nz = 0, mid = 0;
    const uint8_t* buf = dos32_mem(pa);
    if (span > 4096) span = 4096;
    if (buf) for (unsigned i = 0; i < span; i++) { if (buf[i]) nz++; if (buf[i] != 0x80) mid++; }
    int k = snprintf(out, n,
             "sb: %Xh IRQ %d DMA %d/%d | DSP %s rate %d %s block %u len %u left %u pos %.2f speaker %d stereo %d paused %d irq %d"
             " | DMA %05X count %u mode %02X %s | FM %u writes, %d queued",
             base, irq_line, dma_ch, dma16_ch,
             mode_name[dsp.mode & 3], dsp.rate, dsp.use16 ? "16-bit" : "8-bit",
             dsp.block, dsp.len, dsp.left, dsp.pos,
             dsp.speaker, dsp.stereo, dsp.paused, (int)dsp.irq,
             pa, (unsigned)d->count, d->mode, d->masked ? "masked" : "on",
             fm_writes, wq_w - wq_r);
    if (k > 0 && (size_t)k < n)
        snprintf(out + k, n - (size_t)k,
                 " | window %05X %02X%02X%02X%02X, %u/%u not silent, %u/%u not 80h"
                 " | mixer master %02X/%02X voice %02X/%02X fm %02X/%02X%s"
                 " | digital gain %.1f | blocks %u raised, %u taken, %u no handler",
                 pa, buf ? buf[0] : 0, buf ? buf[1] : 0, buf ? buf[2] : 0, buf ? buf[3] : 0,
                 nz, span, mid, span,
                 dsp.mix[0x30], dsp.mix[0x31], dsp.mix[0x32], dsp.mix[0x33], dsp.mix[0x34], dsp.mix[0x35],
                 dsp.mix_sb16 ? " sb16" : " pro",
                 dsp.use16 ? PCM_GAIN16 : dsp_gain, blocks_raised, blocks_taken, blocks_nohandler);
}