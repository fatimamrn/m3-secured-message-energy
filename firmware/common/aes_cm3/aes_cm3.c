/*
 * RIOT cipher interface on the Cortex-M3 AES of cortexm-AES (CM3_1T: one T-table in
 * SRAM, unrolled rounds), so that RIOT's CCM mode runs on it unchanged.
 *
 * Two differences with RIOT's own AES (sys/crypto/aes.c), both measured for the article:
 * the round keys are expanded once, when the key is set, where RIOT's aes_encrypt()
 * expands them again for every block; and the rounds are hand-written Thumb-2.
 *
 * The assembly loads and stores the 16-byte blocks with LDM/STM, which fault on an
 * address that is not a multiple of 4 on the Cortex-M3: blocks that are not aligned go
 * through aligned copies.
 */
#include <stdint.h>
#include <string.h>

#include "container.h"

#include "aes_cm3.h"

void CM3_1T_AES128_keyschedule_enc(uint8_t *rk, const uint8_t *key);
void CM3_1T_AES256_keyschedule_enc(uint8_t *rk, const uint8_t *key);
void CM3_1T_AES128_encrypt_unrolled(const uint8_t *rk, const uint8_t *in, uint8_t *out);
void CM3_1T_AES256_encrypt_unrolled(const uint8_t *rk, const uint8_t *in, uint8_t *out);

static int _init(cipher_context_t *ctx, const uint8_t *key, uint8_t key_size)
{
    aes_cm3_t *aes = container_of(ctx, aes_cm3_t, cipher.context);
    uint32_t key_words[8];

    if (key_size != 16 && key_size != 32) {
        return CIPHER_ERR_INVALID_KEY_SIZE;
    }
    /* the key schedules read the key with word loads too */
    memcpy(key_words, key, key_size);
    if (key_size == 16) {
        CM3_1T_AES128_keyschedule_enc((uint8_t *)aes->rk, (const uint8_t *)key_words);
        aes->rounds = 10;
    }
    else {
        CM3_1T_AES256_keyschedule_enc((uint8_t *)aes->rk, (const uint8_t *)key_words);
        aes->rounds = 14;
    }
    memset(key_words, 0, sizeof(key_words));
    return CIPHER_INIT_SUCCESS;
}

static void _block(const aes_cm3_t *aes, const uint8_t *in, uint8_t *out)
{
    if (aes->rounds == 10) {
        CM3_1T_AES128_encrypt_unrolled((const uint8_t *)aes->rk, in, out);
    }
    else {
        CM3_1T_AES256_encrypt_unrolled((const uint8_t *)aes->rk, in, out);
    }
}

/* returns 1, as RIOT's aes_encrypt(): its CCM mode checks for that value */
static int _encrypt(const cipher_context_t *ctx, const uint8_t *in, uint8_t *out)
{
    const aes_cm3_t *aes = container_of(ctx, aes_cm3_t, cipher.context);

    if ((((uintptr_t)in) | ((uintptr_t)out)) & 3) {
        uint32_t in_words[4], out_words[4];
        memcpy(in_words, in, sizeof(in_words));
        _block(aes, (const uint8_t *)in_words, (uint8_t *)out_words);
        memcpy(out, out_words, sizeof(out_words));
    }
    else {
        _block(aes, in, out);
    }
    return 1;
}

/* CCM only uses the forward cipher, in both directions */
static int _decrypt(const cipher_context_t *ctx, const uint8_t *in, uint8_t *out)
{
    (void)ctx;
    (void)in;
    (void)out;
    return CIPHER_ERR_DEC_FAILED;
}

const cipher_interface_t aes_cm3_interface = {
    .block_size = 16,
    .init = _init,
    .encrypt = _encrypt,
    .decrypt = _decrypt,
};
