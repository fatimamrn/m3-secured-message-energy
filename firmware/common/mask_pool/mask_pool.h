/*
 * Random bytes for the masks of the masked Ascon (P6), drawn from Fortuna one request of
 * MASK_POOL_BYTES at a time.
 *
 * Through RIOT's random_bytes(), every 4 bytes are one Fortuna request, and each request
 * ends by making a new generator key: 24 requests for the 96 bytes of one masked
 * encryption. Here the 96 bytes come from one request. The masked code draws 12 times
 * 8 bytes per encryption or decryption whatever the message length (measured on the
 * M3), so one request serves one operation.
 */
#ifndef MASK_POOL_H
#define MASK_POOL_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* bytes asked from Fortuna at a time: 12 draws of 8 bytes */
#define MASK_POOL_BYTES  96

/*
 * Writes len random bytes to out. When the pool is empty it is filled again by one
 * Fortuna request; each byte is given once, then wiped from the pool. The first call
 * seeds the generator from random_bytes(). Not thread safe: the masked Ascon runs from
 * one thread in our firmwares.
 */
void mask_pool_get(uint8_t *out, size_t len);

#ifdef __cplusplus
}
#endif

#endif /* MASK_POOL_H */
