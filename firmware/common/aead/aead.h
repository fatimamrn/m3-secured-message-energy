/*
 * One AEAD interface for the five algorithms measured here.
 * It follows RFC 5116: the inputs are a key, a nonce, the plaintext and the associated
 * data; the output is the ciphertext followed by a 16-byte tag. Decryption gives the
 * plaintext back only when the tag is right, and nothing at all otherwise.
 */

#ifndef AEAD_H
#define AEAD_H

#include <stddef.h>
#include <stdint.h>

#include "crypto/ciphers.h"
/* built with AES_IMPL=cm3: AES of firmware/common/aes_cm3 under CCM */
#if defined(AEAD_AES_CM3) && AEAD_AES_CM3
#include "aes_cm3.h"
#endif

#ifdef __cplusplus
extern "C" {
#endif

#define AEAD_TAG_LEN      16
#define AEAD_MAX_KEY_LEN  32

typedef enum {
    AEAD_AES128_CCM,
    AEAD_AES256_CCM,
    AEAD_ASCON128,
    AEAD_ASCON128_MASKED,
    AEAD_CHACHA20_POLY1305,
    AEAD_COUNT
} aead_alg_t;

enum {
    AEAD_OK = 0,
    AEAD_ERR_TAG = -1,      /* wrong tag: the data was changed, or the key is wrong */
    AEAD_ERR_ARG = -2,      /* unknown algorithm or bad length */
    AEAD_ERR_LIB = -3,      /* the library refused the call */
};

typedef struct {
    const char *name;
    uint8_t key_len;
    uint8_t nonce_len;
} aead_info_t;

/* the key is set up once, then kept until the next rotation */
typedef struct {
    aead_alg_t alg;
    union {
#if defined(AEAD_AES_CM3) && AEAD_AES_CM3
        aes_cm3_t aes_cm3;              /* cipher and round keys, for CCM (AES_IMPL=cm3) */
#endif
        cipher_t aes;                   /* AES key schedule, for CCM */
        uint8_t key[AEAD_MAX_KEY_LEN];  /* raw key, for the others */
    } u;
} aead_ctx_t;

const aead_info_t *aead_info(aead_alg_t alg);

/* 1 if this firmware has the algorithm: the build may name fewer (AEAD_ALGS), and
 * Ascon (ARM assembly) is left out on native */
int aead_available(aead_alg_t alg);

int aead_init(aead_ctx_t *ctx, aead_alg_t alg, const uint8_t *key);

/* out receives msg_len + AEAD_TAG_LEN bytes */
int aead_encrypt(const aead_ctx_t *ctx, const uint8_t *nonce,
                 const uint8_t *ad, size_t ad_len,
                 const uint8_t *msg, size_t msg_len, uint8_t *out);

/* msg receives in_len - AEAD_TAG_LEN bytes, and is wiped if the tag is wrong */
int aead_decrypt(const aead_ctx_t *ctx, const uint8_t *nonce,
                 const uint8_t *ad, size_t ad_len,
                 const uint8_t *in, size_t in_len, uint8_t *msg);

/* erase the key, for instance after a rotation */
void aead_wipe(aead_ctx_t *ctx);

#ifdef __cplusplus
}
#endif

#endif /* AEAD_H */
