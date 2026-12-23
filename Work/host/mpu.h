/* An MPU-401 in UART mode on the bus (mpu.c), playing General MIDI on the host's MIDI
 * output: the bytes a program writes to 330h, as short messages to Windows' MIDI mapper. */
#pragma once
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Puts the chip at `port` (330h: data at port, status/command at port+1). */
void mpu_init(uint32_t port);

/* dos32's port hooks for it: 1 if the port was the chip's. */
int mpu_port_in(uint32_t port, uint8_t* v);
int mpu_port_out(uint32_t port, uint8_t v);

/* One MIDI byte for the same output: the Sound Blaster's DSP (38h) sends its MIDI here. */
void mpu_send(uint8_t b);

#ifdef __cplusplus
}
#endif