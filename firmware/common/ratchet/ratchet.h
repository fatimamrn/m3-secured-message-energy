/*
 * Light rotation: the key of the next
 * epoch is HKDF(current key, "ratchet", epoch number), then the old key is
 * wiped. No radio message: both ends compute the same chain on their own.
 *
 * HKDF-SHA256 (RFC 5869) from TinyCrypt: IKM = current key, no salt (so 32
 * zero bytes, section 2.2), info = "ratchet" then the number of the new epoch
 * on 4 bytes in network byte order, L = key length. The extract step is kept
 * because expand needs a key of at least 32 bytes (section 2.3), and the
 * AES-128 and Ascon keys have 16.
 */
#ifndef RATCHET_H
#define RATCHET_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define RATCHET_LABEL        "ratchet"
#define RATCHET_MAX_KEY_LEN  32

/*
 * Replaces key with the key of the given epoch and wipes the temporary values.
 * Other copies of the old key, such as an AEAD context, are the caller's to wipe.
 * Returns 0, or -1 on a bad length or a TinyCrypt error (key left unchanged).
 */
int ratchet_next(uint8_t *key, size_t key_len, uint32_t epoch);

#ifdef __cplusplus
}
#endif

#endif /* RATCHET_H */
