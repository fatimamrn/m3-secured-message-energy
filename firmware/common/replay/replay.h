/*
 * Anti-replay on reception (counter in the nonce, reception window).
 *
 * Window: the sliding window of IPsec ESP and DTLS (RFC 4303 section 3.4.3,
 * RFC 6347 section 4.1.2.6), with the size OSCORE takes by default (RFC 8613
 * section 3.2.2), set in config/default.yaml. Its right edge is the largest
 * counter taken; a counter left of the window, or one already taken, is
 * refused. The window moves only after the AEAD tag checks, so a forged
 * message cannot push it.
 *
 * Message on the air: explicit nonce (sender id on 4 bytes, then counter on 4
 * bytes) | ciphertext | tag. The rest of the nonce is zeros and is not sent
 * (RFC 5116 section 3.2.1: the distinct part and the counter are the explicit
 * part). This is the nonce layout of firmware/common/nonce. A message whose
 * sender id is not the peer's is refused, so a device's own message sent back
 * to it is refused too.
 *
 * Checking and updating must be done as one step (RFC 8613 section 7.4):
 * replay_open does both; a caller with several threads holds a lock around it.
 */
#ifndef REPLAY_H
#define REPLAY_H

#include <stddef.h>
#include <stdint.h>

#include "aead.h"

#ifdef __cplusplus
extern "C" {
#endif

#define REPLAY_EXPLICIT_LEN  8      /* sender id and counter */
#define REPLAY_MAX_NONCE     16     /* longest nonce of the AEAD interface (Ascon) */

enum {
    REPLAY_OK         =  0,
    REPLAY_ERR_OLD    = -1,     /* counter left of the window */
    REPLAY_ERR_SEEN   = -2,     /* counter already taken */
    REPLAY_ERR_SENDER = -3,     /* not sent by the peer */
    REPLAY_ERR_TAG    = -4,     /* AEAD tag wrong */
    REPLAY_ERR_ARG    = -5,     /* bad length or nonce */
};

typedef struct {
    uint64_t seen;      /* bit i set: counter top - i was taken */
    uint32_t top;       /* largest counter taken */
    uint8_t started;    /* a counter was taken under this key */
} replay_t;

/* Empties the window; done at each new key, since counters start again from zero. */
void replay_reset(replay_t *w);

/* REPLAY_OK if ctr may be taken, REPLAY_ERR_OLD or REPLAY_ERR_SEEN otherwise. */
int replay_check(const replay_t *w, uint32_t ctr);

/* Marks ctr as taken; only after its message passed the AEAD check. */
void replay_update(replay_t *w, uint32_t ctr);

/*
 * Sender: out = explicit nonce | ciphertext | tag, so msg_len + 8 + 16 bytes.
 * nonce comes from nonce_next() and has the length of the algorithm.
 */
int replay_seal(const aead_ctx_t *ctx, const uint8_t *nonce,
                const uint8_t *ad, size_t ad_len,
                const uint8_t *msg, size_t msg_len, uint8_t *out);

/*
 * Receiver: checks and opens in = explicit nonce | ciphertext | tag from the
 * given peer; msg receives in_len - 8 - 16 bytes. The window moves only when
 * every check passes.
 */
int replay_open(replay_t *w, const aead_ctx_t *ctx, uint32_t peer,
                const uint8_t *ad, size_t ad_len,
                const uint8_t *in, size_t in_len, uint8_t *msg);

#ifdef __cplusplus
}
#endif

#endif /* REPLAY_H */
