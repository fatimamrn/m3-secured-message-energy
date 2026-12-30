/*
 * Full rotation: a fresh X25519 exchange,
 * signed with the long-term Ed25519 keys installed at enrolment, then
 * new key = HKDF(shared secret, transcript). Two radio messages:
 *
 *   R1, sensor -> gateway: epoch (4 bytes) | E_S (32) | sensor signature (64)
 *   R2, gateway -> sensor: E_G (32) | gateway signature (64)
 *
 * Transcript: PK_S | PK_G | epoch | E_S | E_G, where PK_S and PK_G are the
 * long-term public keys and E_S and E_G the ephemeral X25519 keys. Each side
 * signs the SHA-256 hash of what it knows when it signs: TH1 (without E_G) for
 * the sensor, TH2 (with E_G) for the gateway.
 * Signed content (RFC 8446 section 4.4.3): 64 bytes 0x20 | context | 0x00 | TH,
 * with one context string per side.
 * Shared secret: X25519 (RFC 7748), refused if all zero (RFC 8446 section 7.4.2).
 * New key: HKDF-SHA256 with salt = TH2 and IKM = shared secret, as EDHOC makes
 * PRK_2e (RFC 9528), info = "full rotation", L = key length.
 * The gateway takes R1 only for an epoch larger than its current one, so an old
 * R1 cannot be replayed. Ephemeral and shared secrets are wiped after use.
 */
#ifndef FULL_ROTATION_H
#define FULL_ROTATION_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define FULL_ROTATION_R1_LEN       (4 + 32 + 64)
#define FULL_ROTATION_R2_LEN       (32 + 64)
#define FULL_ROTATION_MAX_KEY_LEN  32

enum {
    FULL_ROTATION_OK        =  0,
    FULL_ROTATION_ERR_EPOCH = -1,   /* epoch not larger than the current one */
    FULL_ROTATION_ERR_SIG   = -2,   /* signature does not check */
    FULL_ROTATION_ERR_ZERO  = -3,   /* shared secret all zero */
    FULL_ROTATION_ERR_ARG   = -4,   /* bad key length */
    FULL_ROTATION_ERR_LIB   = -5,   /* SHA-256 or HKDF failed */
};

/* long-term keys of the pair, from enrolment */
typedef struct {
    const uint8_t *secret;          /* own Ed25519 secret key, 64 bytes (Monocypher layout) */
    const uint8_t *sensor_public;   /* PK_S */
    const uint8_t *gateway_public;  /* PK_G */
} full_rotation_ids_t;

/* sensor state between R1 and R2 */
typedef struct {
    uint32_t epoch;
    uint8_t eph_secret[32];
    uint8_t eph_public[32];
} full_rotation_t;

/*
 * Sensor: starts the rotation to a new epoch and writes R1.
 * random: 32 bytes from the seeded generator, used as the ephemeral X25519 secret.
 */
int full_rotation_start(full_rotation_t *s, const full_rotation_ids_t *ids, uint32_t epoch,
                        const uint8_t random[32], uint8_t r1[FULL_ROTATION_R1_LEN]);

/*
 * Gateway: checks R1, then writes R2 and makes the new key; *epoch gets the
 * new epoch. R2 is sent only if this returns FULL_ROTATION_OK.
 */
int full_rotation_answer(const full_rotation_ids_t *ids, uint32_t current_epoch,
                         const uint8_t r1[FULL_ROTATION_R1_LEN], const uint8_t random[32],
                         uint8_t r2[FULL_ROTATION_R2_LEN], uint8_t *key, size_t key_len,
                         uint32_t *epoch);

/*
 * Sensor: checks R2 and makes the new key, then wipes its state. On a bad
 * signature the state is kept, so a forged R2 cannot block the real one.
 */
int full_rotation_finish(full_rotation_t *s, const full_rotation_ids_t *ids,
                         const uint8_t r2[FULL_ROTATION_R2_LEN], uint8_t *key, size_t key_len);

/* Sensor: gives up (no R2 in time) and wipes the state. */
void full_rotation_abort(full_rotation_t *s);

#ifdef __cplusplus
}
#endif

#endif /* FULL_ROTATION_H */
