/*
 * mpu.c - an MPU-401 in UART mode at 330h/331h: General MIDI music for a program that drives
 * the chip itself, played on the host's MIDI output (Windows' MIDI mapper: the Microsoft GS
 * Wavetable Synth, or whatever the user pointed the mapper at).
 *
 * A program using the card's music (Armored Fist 2's "General MIDI" music device) resets the
 * chip (FFh -> FEh), puts it in UART mode (3Fh -> FEh) and then writes MIDI bytes to 330h.
 * Here those bytes are parsed -- running status kept, as a sequencer sends it -- and handed
 * to winmm one short message at a time. System messages (F0h up: the GM reset and the like)
 * are dropped: the synthesizer keeps its state between tunes, as a MIDI module did.
 *
 * The status port's bits are inverted, as an MPU-401's are: bit 6 clear while the chip can
 * take a command or a byte (set while it cannot), and bit 7 clear while a reply waits in the
 * read buffer, set while that buffer is empty. So a chip with nothing to say reads 80h, and
 * one holding an FEx answer reads 00h. (A driver that saw 40h -- busy -- here gave up on GM
 * music altogether.) The Sound Blaster's own MIDI output (its DSP's 38h command) comes
 * through mpu_send too, so a program that sends its music that way is heard the same.
 */
#include "compat.h"
#ifdef _WIN32
#include <mmsystem.h>
#endif
#include <stdint.h>
#include <stdio.h>

#include "dos32.h"
#include "mpu.h"

static struct {
    uint32_t port;
    uint8_t q[16];                                          /* what it has for the program to read */
    int qr, qw;
    uint8_t last;
    uint8_t status, data[2]; int nd;                        /* the MIDI stream's running status */
} m;

static void reply(uint8_t v) { m.q[m.qw++ & 15] = v; }

#ifdef _WIN32
static HMIDIOUT out;
static int tried;

static void open_out(void) {
    if (out || tried) return;
    tried = 1;
    if (midiOutOpen(&out, MIDI_MAPPER, 0, 0, CALLBACK_NULL) != MMSYSERR_NOERROR) {
        out = NULL;
        dos32_logf("[mpu] no MIDI output device: General MIDI music is silent\n");
        return;
    }
    MIDIOUTCAPSA caps;
    if (midiOutGetDevCapsA(MIDI_MAPPER, &caps, sizeof caps) == MMSYSERR_NOERROR)
        dos32_logf("[mpu] opened the host's MIDI output: %s\n", caps.szPname);
    else
        dos32_logf("[mpu] opened the host's MIDI output\n");
}
#endif

/* One MIDI byte in, to the host's MIDI output. A note on at velocity 0 is a note off (as the
 * sequencer's own notes' ends are often sent). The first bytes and messages are logged: the
 * record then says whether the program's music reaches the host at all. */
static unsigned midi_bytes, midi_msgs;
static void send(uint8_t b) {
    unsigned nb = midi_bytes++;
    if (nb < 24) dos32_logf("[mpu] writes %02X%s\n", b, nb ? "" : " (first)");
    if (b >= 0xF8) return;                                  /* clock, active sensing */
    if (b >= 0xF0) { m.status = 0; m.nd = 0; return; }      /* system common, SysEx */
    if (b & 0x80) { m.status = b; m.nd = 0; return; }       /* a new status, and running status */
    if (!m.status) return;
    int hi = m.status & 0xF0, need = (hi == 0xC0 || hi == 0xD0) ? 1 : 2;
    m.data[m.nd++] = b;
    if (m.nd < need) return;
    m.nd = 0;
#ifdef _WIN32
    open_out();
    if (!out) return;
    uint8_t st = m.status;
    if (hi == 0x90 && m.data[1] == 0) st = (uint8_t)((st & 0x0F) | 0x80);
    if (midi_msgs < 16) {
        if (need == 1) dos32_logf("[mpu] message %u: %02X %02X\n", midi_msgs + 1, st, m.data[0]);
        else dos32_logf("[mpu] message %u: %02X %02X %02X\n", midi_msgs + 1, st, m.data[0], m.data[1]);
    } else if (midi_msgs == 16) dos32_logf("[mpu] further messages not logged\n");
    midi_msgs++;
    midiOutShortMsg(out, (DWORD)st | (DWORD)m.data[0] << 8 | (DWORD)m.data[1] << 16);
#else
    midi_msgs++;
#endif
}

void mpu_send(uint8_t b) { send(b); }

/* The command port: a reset (FFh) answers FEh, and UART mode (3Fh) answers FEh. After a reset
 * the chip takes MIDI bytes at once as well: a program that skips the 3Fh is not left mute. */
static void command(uint8_t v) {
    static unsigned n;
    if (n < 8) { dos32_logf("[mpu] command %02X%s\n", v, n ? "" : " (first)"); n++; }
    if (v == 0xFF) {
        m.qr = m.qw = 0; m.last = 0; m.status = 0; m.nd = 0;
        reply(0xFE);
        return;
    }
    if (v == 0x3F) reply(0xFE);                             /* enter UART mode */
}

int mpu_port_in(uint32_t p, uint8_t* v) {
    static uint8_t seen[2];
    if (p != m.port && p != m.port + 1) return 0;
    if (p & 1)
        /* Bit 7: set when the read buffer is empty, clear with a reply in it. Bit 6: clear
           both ways -- the chip is always ready to take a command or a byte here. */
        *v = (uint8_t)(m.qr != m.qw ? 0x00 : 0x80);
    else {
        if (m.qr != m.qw) m.last = m.q[m.qr++ & 15];
        *v = m.last;
    }
    if (!seen[p - m.port]) { seen[p - m.port] = 1; dos32_logf("[mpu] in %Xh -> %02X (first)\n", p, *v); }
    return 1;
}

int mpu_port_out(uint32_t p, uint8_t v) {
    static uint8_t seen[2];
    if (p != m.port && p != m.port + 1) return 0;
    if (!seen[p - m.port]) { seen[p - m.port] = 1; dos32_logf("[mpu] out %Xh = %02X (first)\n", p, v); }
    if (p & 1) command(v);
    else send(v);
    return 1;
}

void mpu_init(uint32_t port) {
    m.port = port;
    m.qr = m.qw = 0; m.last = 0; m.status = 0; m.nd = 0;
    dos32_logf("[mpu] MPU-401 UART at %Xh, General MIDI on the host's MIDI output\n", port);
}