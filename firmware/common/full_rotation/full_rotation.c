#include <string.h>

#include "monocypher.h"
#include "monocypher-ed25519.h"
#include <tinycrypt/constants.h>
#include <tinycrypt/hkdf.h>
#include <tinycrypt/sha256.h>

#include "full_rotation.h"

#define CTX_SENSOR      "full rotation, sensor"
#define CTX_GATEWAY     "full rotation, gateway"
#define INFO            "full rotation"
#define PAD_LEN         64
#define HASH_LEN        TC_SHA256_DIGEST_SIZE
/* longest signed content: pad, context, separator, hash */
#define SIGNED_MAX      (PAD_LEN + sizeof(CTX_GATEWAY) + HASH_LEN)

static void _put_be32(uint8_t *buf, uint32_t v)
{
    buf[0] = v >> 24;
    buf[1] = v >> 16;
    buf[2] = v >> 8;
    buf[3] = v;
}

/* TH = SHA-256(PK_S | PK_G | epoch | E_S), with E_G at the end once it is known */
static int _transcript(uint8_t th[HASH_LEN], const full_rotation_ids_t *ids,
                       const uint8_t epoch_be[4], const uint8_t e_s[32], const uint8_t *e_g)
{
    struct tc_sha256_state_struct h;

    if (tc_sha256_init(&h) != TC_CRYPTO_SUCCESS
        || tc_sha256_update(&h, ids->sensor_public, 32) != TC_CRYPTO_SUCCESS
        || tc_sha256_update(&h, ids->gateway_public, 32) != TC_CRYPTO_SUCCESS
        || tc_sha256_update(&h, epoch_be, 4) != TC_CRYPTO_SUCCESS
        || tc_sha256_update(&h, e_s, 32) != TC_CRYPTO_SUCCESS
        || (e_g != NULL && tc_sha256_update(&h, e_g, 32) != TC_CRYPTO_SUCCESS)
        || tc_sha256_final(th, &h) != TC_CRYPTO_SUCCESS) {
        return FULL_ROTATION_ERR_LIB;
    }
    return FULL_ROTATION_OK;
}

/* signed content laid out as in RFC 8446 section 4.4.3 */
static size_t _signed_content(uint8_t *buf, const char *ctx, const uint8_t th[HASH_LEN])
{
    size_t ctx_len = strlen(ctx);

    memset(buf, 0x20, PAD_LEN);
    memcpy(buf + PAD_LEN, ctx, ctx_len);
    buf[PAD_LEN + ctx_len] = 0;
    memcpy(buf + PAD_LEN + ctx_len + 1, th, HASH_LEN);
    return PAD_LEN + ctx_len + 1 + HASH_LEN;
}

static void _sign(uint8_t sig[64], const uint8_t secret[64], const char *ctx,
                  const uint8_t th[HASH_LEN])
{
    uint8_t buf[SIGNED_MAX];

    crypto_ed25519_sign(sig, secret, buf, _signed_content(buf, ctx, th));
}

static int _check(const uint8_t sig[64], const uint8_t public_key[32], const char *ctx,
                  const uint8_t th[HASH_LEN])
{
    uint8_t buf[SIGNED_MAX];

    if (crypto_ed25519_check(sig, public_key, buf, _signed_content(buf, ctx, th)) != 0) {
        return FULL_ROTATION_ERR_SIG;
    }
    return FULL_ROTATION_OK;
}

/* X25519, then HKDF with salt = TH2, as EDHOC makes PRK_2e */
static int _derive(uint8_t *key, size_t key_len, const uint8_t eph_secret[32],
                   const uint8_t peer_public[32], const uint8_t th2[HASH_LEN])
{
    uint8_t shared[32], prk[HASH_LEN];
    uint8_t any = 0;
    int res = FULL_ROTATION_OK;

    crypto_x25519(shared, eph_secret, peer_public);
    /* all-zero check by ORing the bytes together (RFC 7748 section 6.1) */
    for (unsigned i = 0; i < sizeof(shared); i++) {
        any |= shared[i];
    }
    if (any == 0) {
        res = FULL_ROTATION_ERR_ZERO;
    }
    else if (tc_hkdf_extract(shared, sizeof(shared), th2, HASH_LEN, prk) != TC_CRYPTO_SUCCESS
             || tc_hkdf_expand(prk, INFO, sizeof(INFO) - 1, key_len, key) != TC_CRYPTO_SUCCESS) {
        res = FULL_ROTATION_ERR_LIB;
    }
    if (res != FULL_ROTATION_OK) {
        crypto_wipe(key, key_len);
    }
    crypto_wipe(shared, sizeof(shared));
    crypto_wipe(prk, sizeof(prk));
    return res;
}

int full_rotation_start(full_rotation_t *s, const full_rotation_ids_t *ids, uint32_t epoch,
                        const uint8_t random[32], uint8_t r1[FULL_ROTATION_R1_LEN])
{
    uint8_t th1[HASH_LEN];
    int res;

    s->epoch = epoch;
    memcpy(s->eph_secret, random, 32);
    crypto_x25519_public_key(s->eph_public, s->eph_secret);
    _put_be32(r1, epoch);
    memcpy(r1 + 4, s->eph_public, 32);
    res = _transcript(th1, ids, r1, s->eph_public, NULL);
    if (res == FULL_ROTATION_OK) {
        _sign(r1 + 36, ids->secret, CTX_SENSOR, th1);
    }
    else {
        crypto_wipe(s, sizeof(*s));
    }
    return res;
}

int full_rotation_answer(const full_rotation_ids_t *ids, uint32_t current_epoch,
                         const uint8_t r1[FULL_ROTATION_R1_LEN], const uint8_t random[32],
                         uint8_t r2[FULL_ROTATION_R2_LEN], uint8_t *key, size_t key_len,
                         uint32_t *epoch)
{
    const uint8_t *e_s = r1 + 4;
    uint8_t th[HASH_LEN], eph_secret[32];
    uint32_t e = ((uint32_t)r1[0] << 24) | ((uint32_t)r1[1] << 16)
                 | ((uint32_t)r1[2] << 8) | r1[3];
    int res;

    if (key_len == 0 || key_len > FULL_ROTATION_MAX_KEY_LEN) {
        return FULL_ROTATION_ERR_ARG;
    }
    /* a replayed R1 carries an old epoch */
    if (e <= current_epoch) {
        return FULL_ROTATION_ERR_EPOCH;
    }
    res = _transcript(th, ids, r1, e_s, NULL);
    if (res == FULL_ROTATION_OK) {
        res = _check(r1 + 36, ids->sensor_public, CTX_SENSOR, th);
    }
    if (res != FULL_ROTATION_OK) {
        return res;
    }

    memcpy(eph_secret, random, 32);
    crypto_x25519_public_key(r2, eph_secret);
    res = _transcript(th, ids, r1, e_s, r2);
    if (res == FULL_ROTATION_OK) {
        _sign(r2 + 32, ids->secret, CTX_GATEWAY, th);
        res = _derive(key, key_len, eph_secret, e_s, th);
    }
    crypto_wipe(eph_secret, sizeof(eph_secret));
    if (res == FULL_ROTATION_OK) {
        *epoch = e;
    }
    return res;
}

int full_rotation_finish(full_rotation_t *s, const full_rotation_ids_t *ids,
                         const uint8_t r2[FULL_ROTATION_R2_LEN], uint8_t *key, size_t key_len)
{
    uint8_t th2[HASH_LEN], epoch_be[4];
    int res;

    if (key_len == 0 || key_len > FULL_ROTATION_MAX_KEY_LEN) {
        return FULL_ROTATION_ERR_ARG;
    }
    _put_be32(epoch_be, s->epoch);
    res = _transcript(th2, ids, epoch_be, s->eph_public, r2);
    if (res == FULL_ROTATION_OK) {
        res = _check(r2 + 32, ids->gateway_public, CTX_GATEWAY, th2);
    }
    if (res == FULL_ROTATION_ERR_SIG) {
        return res;
    }
    if (res == FULL_ROTATION_OK) {
        res = _derive(key, key_len, s->eph_secret, r2, th2);
    }
    crypto_wipe(s, sizeof(*s));
    return res;
}

void full_rotation_abort(full_rotation_t *s)
{
    crypto_wipe(s, sizeof(*s));
}
