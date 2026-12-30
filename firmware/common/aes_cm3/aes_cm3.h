/*
 * AES for RIOT's cipher API, on the Cortex-M3 assembly of cortexm-AES (see README.md).
 *
 * RIOT's CCM mode only hands the cipher context (a few bytes) to the block function, too
 * small for round keys. So the cipher sits at the start of aes_cm3_t, with the round keys
 * after it: the block function finds them from the context's address.
 */
#ifndef AES_CM3_H
#define AES_CM3_H

#include <stdint.h>

#include "crypto/ciphers.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    cipher_t cipher;
    uint32_t rk[60];    /* round keys: 15 x 16 bytes for AES-256, 11 x 16 for AES-128 */
    uint8_t rounds;     /* 10 or 14 */
} aes_cm3_t;

extern const cipher_interface_t aes_cm3_interface;

/* the id to give cipher_init(), as CIPHER_AES for RIOT's own AES */
#define CIPHER_AES_CM3  (&aes_cm3_interface)

#ifdef __cplusplus
}
#endif

#endif /* AES_CM3_H */
