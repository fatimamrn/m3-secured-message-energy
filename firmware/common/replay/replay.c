#include <string.h>

#include "aead.h"
#include "msg_params.h"
#include "replay.h"

#define WINDOW  MSG_REPLAY_WINDOW

#if WINDOW < 32 || WINDOW > 64
#error "MSG_REPLAY_WINDOW must be from 32 (RFC 4303 minimum) to 64 (one 64-bit map)"
#endif

static uint32_t _get_be32(const uint8_t *buf)
{
    return ((uint32_t)buf[0] << 24) | ((uint32_t)buf[1] << 16)
           | ((uint32_t)buf[2] << 8) | buf[3];
}

void replay_reset(replay_t *w)
{
    memset(w, 0, sizeof(*w));
}

int replay_check(const replay_t *w, uint32_t ctr)
{
    /* nothing taken yet, or right of the window */
    if (!w->started || ctr > w->top) {
        return REPLAY_OK;
    }
    if (w->top - ctr >= WINDOW) {
        return REPLAY_ERR_OLD;
    }
    if (w->seen & ((uint64_t)1 << (w->top - ctr))) {
        return REPLAY_ERR_SEEN;
    }
    return REPLAY_OK;
}

void replay_update(replay_t *w, uint32_t ctr)
{
    if (!w->started) {
        w->started = 1;
        w->top = ctr;
        w->seen = 1;
    }
    else if (ctr > w->top) {
        /* the window slides right; counters that leave it are dropped */
        uint32_t shift = ctr - w->top;

        w->seen = (shift >= 64) ? 0 : w->seen << shift;
        w->seen |= 1;
        w->top = ctr;
    }
    else if (w->top - ctr < WINDOW) {
        w->seen |= (uint64_t)1 << (w->top - ctr);
    }
}

int replay_seal(const aead_ctx_t *ctx, const uint8_t *nonce,
                const uint8_t *ad, size_t ad_len,
                const uint8_t *msg, size_t msg_len, uint8_t *out)
{
    size_t n = aead_info(ctx->alg)->nonce_len;

    /* only the explicit part is sent, so the rest must be the zeros the receiver puts back */
    for (size_t i = 0; i < n - REPLAY_EXPLICIT_LEN; i++) {
        if (nonce[i] != 0) {
            return REPLAY_ERR_ARG;
        }
    }
    memcpy(out, nonce + n - REPLAY_EXPLICIT_LEN, REPLAY_EXPLICIT_LEN);
    if (aead_encrypt(ctx, nonce, ad, ad_len, msg, msg_len, out + REPLAY_EXPLICIT_LEN) != AEAD_OK) {
        return REPLAY_ERR_ARG;
    }
    return REPLAY_OK;
}

int replay_open(replay_t *w, const aead_ctx_t *ctx, uint32_t peer,
                const uint8_t *ad, size_t ad_len,
                const uint8_t *in, size_t in_len, uint8_t *msg)
{
    uint8_t nonce[REPLAY_MAX_NONCE] = { 0 };
    size_t n = aead_info(ctx->alg)->nonce_len;
    uint32_t ctr;
    int res;

    if (in_len < REPLAY_EXPLICIT_LEN + AEAD_TAG_LEN || n > sizeof(nonce)) {
        return REPLAY_ERR_ARG;
    }
    /* not from the peer, for instance our own message sent back to us */
    if (_get_be32(in) != peer) {
        return REPLAY_ERR_SENDER;
    }
    /* the cheap check first, before any decryption (RFC 4303 section 3.4.3) */
    ctr = _get_be32(in + 4);
    res = replay_check(w, ctr);
    if (res != REPLAY_OK) {
        return res;
    }
    memcpy(nonce + n - REPLAY_EXPLICIT_LEN, in, REPLAY_EXPLICIT_LEN);
    res = aead_decrypt(ctx, nonce, ad, ad_len, in + REPLAY_EXPLICIT_LEN,
                       in_len - REPLAY_EXPLICIT_LEN, msg);
    if (res != AEAD_OK) {
        return (res == AEAD_ERR_TAG) ? REPLAY_ERR_TAG : REPLAY_ERR_ARG;
    }
    /* the window moves only now that the tag checked */
    replay_update(w, ctr);
    return REPLAY_OK;
}
