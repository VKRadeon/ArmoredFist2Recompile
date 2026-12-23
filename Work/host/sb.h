/* A Sound Blaster 16 on the bus (sb.c): the DSP's 8- and 16-bit DMA playback (DSP 4.05), the
 * 8237 DMA controllers and the card's interrupt, the mixer, the MPU-401 (mpu.c) at 330h, and
 * the FM chip (opl3.cpp) at 388h and base+0..3, base+8..9, for a program that drives the card
 * itself or through drivers lifted with it. */
#pragma once
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Puts the card on the bus at `port` (220h) with `irq` (5 or 7), 8-bit DMA channel `dma`
 * (0-3) and 16-bit DMA channel `dma16` (5-7), starts its voice in the mixer and its MPU-401
 * at 330h: call after audio_init. dos32's port reads and writes for the card, the DMA
 * controllers and their page registers come here from then on. */
void sb_init(int port, int irq, int dma, int dma16);

/* The card's state in one line (DSP mode, rate, what is left of the block, the DMA
 * channel, the FM queue), for a run's record. Never blocks on the card's lock: it may be
 * called from a fault handler. */
void sb_state(char* out, size_t n);

#ifdef __cplusplus
}
#endif