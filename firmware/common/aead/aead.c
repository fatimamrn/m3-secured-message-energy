#include <string.h>

#include "modules.h"

#include "aead.h"
#include "crypto/helper.h"

/* algorithms built in: all five unless the build names fewer (AEAD_ALGS, Makefile.dep) */
#define HAVE_AES128_CCM     IS_ACTIVE(AEAD_WITH_AES128_CCM)
#define HAVE_AES256_CCM     IS_ACTIVE(AEAD_WITH_AES256_CCM)
#define HAVE_CCM            (HAVE_AES128_CCM || HAVE_AES256_CCM)
#define HAVE_CHACHA         IS_ACTIVE(AEAD_WITH_CHACHA20_POLY1305)
/* the three Ascon versions contain ARM assembly, so native builds leave them out */
#define HAVE_ASCON          (IS_ACTIVE(AEAD_WITH_ASCON) && \
                             (IS_USED(MODULE_ASCON_ARMV7M) || IS_USED(MODULE_ASCON_BI32_ARMV7M)))
#define HAVE_ASCON_MASKED   (IS_ACTIVE(AEAD_WITH_ASCON_MASKED) && IS_USED(MODULE_ASCON_MASKED))

#if HAVE_CCM
#include "crypto/modes/ccm.h"
#endif
#if HAVE_CHACHA
#include "monocypher.h"
#endif
#if HAVE_ASCON
#include "crypto_aead.h"
#endif
#if HAVE_ASCON_MASKED
#include "ascon_masked.h"
#endif

/* key and nonce sizes of each algorithm; the tag is 16 bytes for all */
static const aead_info_t _info[AEAD_COUNT] = {
    [AEAD_AES128_CCM]        = { "AES-128-CCM",          16, 13 },
    [AEAD_AES256_CCM]        = { "AES-256-CCM",          32, 13 },
    [AEAD_ASCON128]          = { "Ascon-AEAD128",        16, 16 },
    [AEAD_ASCON128_MASKED]   = { "Ascon-AEAD128 masked", 16, 16 },
    [AEAD_CHACHA20_POLY1305] = { "ChaCha20-Poly1305",    32, 12 },
};

#if HAVE_CCM
/* CCM length field L, with a nonce of 15 - L bytes (SP 800-38C): L = 2 for 13 bytes */
#define CCM_L  (15 - 13)
/* the AES under CCM: RIOT's own, or the Cortex-M3 assembly with AES_IMPL=cm3 */
#if IS_ACTIVE(AEAD_AES_CM3)
#define CCM_CIPHER(ctx)  (&(ctx)->u.aes_cm3.cipher)
#define CCM_CIPHER_ID    CIPHER_AES_CM3
#else
#define CCM_CIPHER(ctx)  (&(ctx)->u.aes)
#define CCM_CIPHER_ID    CIPHER_AES
#endif

static int _is_ccm(aead_alg_t alg)
{
    return (alg == AEAD_AES128_CCM) || (alg == AEAD_AES256_CCM);
}
#endif

const aead_info_t *aead_info(aead_alg_t alg)
{
    return (alg < AEAD_COUNT) ? &_info[alg] : NULL;
}

int aead_available(aead_alg_t alg)
{
    switch (alg) {
    case AEAD_AES128_CCM:
        return HAVE_AES128_CCM;
    case AEAD_AES256_CCM:
        return HAVE_AES256_CCM;
    case AEAD_ASCON128:
        return HAVE_ASCON;
    case AEAD_ASCON128_MASKED:
        return HAVE_ASCON_MASKED;
    case AEAD_CHACHA20_POLY1305:
        return HAVE_CHACHA;
    default:
        return 0;
    }
}

int aead_init(aead_ctx_t *ctx, aead_alg_t alg, const uint8_t *key)
{
    if (!aead_available(alg)) {
        return AEAD_ERR_ARG;
    }
    memset(ctx, 0, sizeof(*ctx));
    ctx->alg = alg;
#if HAVE_CCM
    if (_is_ccm(alg)) {
        if (cipher_init(CCM_CIPHER(ctx), CCM_CIPHER_ID, key, _info[alg].key_len)
            != CIPHER_INIT_SUCCESS) {
            return AEAD_ERR_LIB;
        }
        return AEAD_OK;
    }
#endif
    memcpy(ctx->u.key, key, _info[alg].key_len);
    return AEAD_OK;
}

int aead_encrypt(const aead_ctx_t *ctx, const uint8_t *nonce,
                 const uint8_t *ad, size_t ad_len,
                 const uint8_t *msg, size_t msg_len, uint8_t *out)
{
#if HAVE_ASCON || HAVE_ASCON_MASKED
    unsigned long long clen;
#endif

    switch (ctx->alg) {
#if HAVE_CCM
    case AEAD_AES128_CCM:
    case AEAD_AES256_CCM: {
        int res = cipher_encrypt_ccm(CCM_CIPHER(ctx), ad, ad_len, AEAD_TAG_LEN, CCM_L,
                                     nonce, _info[ctx->alg].nonce_len, msg, msg_len, out);
        return (res == (int)(msg_len + AEAD_TAG_LEN)) ? AEAD_OK : AEAD_ERR_LIB;
    }
#endif
#if HAVE_ASCON
    case AEAD_ASCON128:
        return (crypto_aead_encrypt(out, &clen, msg, msg_len, ad, ad_len, NULL, nonce,
                                    ctx->u.key) == 0) ? AEAD_OK : AEAD_ERR_LIB;
#endif
#if HAVE_ASCON_MASKED
    case AEAD_ASCON128_MASKED:
        return (ascon_masked_crypto_aead_encrypt(out, &clen, msg, msg_len, ad, ad_len, NULL,
                                                 nonce, ctx->u.key) == 0) ? AEAD_OK : AEAD_ERR_LIB;
#endif
#if HAVE_CHACHA
    case AEAD_CHACHA20_POLY1305: {
        crypto_aead_ctx stream;
        /* a new stream for each message keeps every packet a plain RFC 8439 packet */
        crypto_aead_init_ietf(&stream, ctx->u.key, nonce);
        crypto_aead_write(&stream, out, out + msg_len, ad, ad_len, msg, msg_len);
        crypto_wipe(&stream, sizeof(stream));
        return AEAD_OK;
    }
#endif
    default:
        return AEAD_ERR_ARG;
    }
}

int aead_decrypt(const aead_ctx_t *ctx, const uint8_t *nonce,
                 const uint8_t *ad, size_t ad_len,
                 const uint8_t *in, size_t in_len, uint8_t *msg)
{
#if HAVE_ASCON || HAVE_ASCON_MASKED
    unsigned long long mlen;
#endif
    int res;

    if (in_len < AEAD_TAG_LEN) {
        return AEAD_ERR_ARG;
    }
    size_t ct_len = in_len - AEAD_TAG_LEN;

    switch (ctx->alg) {
#if HAVE_CCM
    case AEAD_AES128_CCM:
    case AEAD_AES256_CCM: {
        int len = cipher_decrypt_ccm(CCM_CIPHER(ctx), ad, ad_len, AEAD_TAG_LEN, CCM_L,
                                     nonce, _info[ctx->alg].nonce_len, in, in_len, msg);
        res = (len == (int)ct_len) ? AEAD_OK
            : (len == CCM_ERR_INVALID_CBC_MAC) ? AEAD_ERR_TAG : AEAD_ERR_LIB;
        break;
    }
#endif
#if HAVE_ASCON
    case AEAD_ASCON128:
        res = (crypto_aead_decrypt(msg, &mlen, NULL, in, in_len, ad, ad_len, nonce,
                                   ctx->u.key) == 0) ? AEAD_OK : AEAD_ERR_TAG;
        break;
#endif
#if HAVE_ASCON_MASKED
    case AEAD_ASCON128_MASKED:
        res = (ascon_masked_crypto_aead_decrypt(msg, &mlen, NULL, in, in_len, ad, ad_len,
                                                nonce, ctx->u.key) == 0) ? AEAD_OK : AEAD_ERR_TAG;
        break;
#endif
#if HAVE_CHACHA
    case AEAD_CHACHA20_POLY1305: {
        crypto_aead_ctx stream;
        crypto_aead_init_ietf(&stream, ctx->u.key, nonce);
        res = (crypto_aead_read(&stream, msg, in + ct_len, ad, ad_len, in, ct_len) == 0)
            ? AEAD_OK : AEAD_ERR_TAG;
        crypto_wipe(&stream, sizeof(stream));
        break;
    }
#endif
    default:
        return AEAD_ERR_ARG;
    }

    /* RFC 5116: no plaintext at all when the tag is wrong (RIOT's CCM writes it first) */
    if (res != AEAD_OK) {
        crypto_secure_wipe(msg, ct_len);
    }
    return res;
}

void aead_wipe(aead_ctx_t *ctx)
{
    crypto_secure_wipe(ctx, sizeof(*ctx));
}
