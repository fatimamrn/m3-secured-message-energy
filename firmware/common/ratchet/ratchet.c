#include <string.h>

#include "crypto/helper.h"
#include <tinycrypt/constants.h>
#include <tinycrypt/hkdf.h>
#include <tinycrypt/sha256.h>

#include "ratchet.h"

#define LABEL_LEN   (sizeof(RATCHET_LABEL) - 1)

int ratchet_next(uint8_t *key, size_t key_len, uint32_t epoch)
{
    uint8_t prk[TC_SHA256_DIGEST_SIZE];
    uint8_t next[RATCHET_MAX_KEY_LEN];
    uint8_t info[LABEL_LEN + 4];
    int res = -1;

    if (key == NULL || key_len == 0 || key_len > RATCHET_MAX_KEY_LEN) {
        return -1;
    }
    memcpy(info, RATCHET_LABEL, LABEL_LEN);
    info[LABEL_LEN] = epoch >> 24;
    info[LABEL_LEN + 1] = epoch >> 16;
    info[LABEL_LEN + 2] = epoch >> 8;
    info[LABEL_LEN + 3] = epoch;

    /* no salt: TinyCrypt then uses 32 zero bytes, as RFC 5869 section 2.2 says */
    if (tc_hkdf_extract(key, key_len, NULL, 0, prk) == TC_CRYPTO_SUCCESS
        && tc_hkdf_expand(prk, info, sizeof(info), key_len, next) == TC_CRYPTO_SUCCESS) {
        memcpy(key, next, key_len);
        res = 0;
    }
    crypto_secure_wipe(prk, sizeof(prk));
    crypto_secure_wipe(next, sizeof(next));
    return res;
}
