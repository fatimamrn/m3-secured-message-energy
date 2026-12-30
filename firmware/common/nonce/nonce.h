/*
 * Nonce counter for the AEAD messages, kept across reboots.
 *
 * Format (RFC 5116 section 3.2): zeros, then the sender id on 4 bytes, then
 * the counter on 4 bytes, both in network byte order. Devices that share a
 * key use different sender ids.
 *
 * Saving (RFC 8613 appendix B.1.1): before a counter value that is a multiple
 * of K is used, it is written to flash. After a reboot the counter goes on
 * from saved + K + F. Here F = K, so the first value after a reboot is itself
 * a multiple of K and is saved before use, even after two quick reboots.
 *
 * The counter goes back to zero only with a new key, and key ids only grow.
 * One nonce_t per device: the flash keeps a single record.
 */
#ifndef NONCE_H
#define NONCE_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define NONCE_COUNTER_LEN   4   /* RFC 5116: 4-byte counter in a 12-byte nonce */
#define NONCE_SENDER_LEN    4
#define NONCE_MIN_LEN       (NONCE_SENDER_LEN + NONCE_COUNTER_LEN)

enum {
    NONCE_OK          =  0,
    NONCE_ERR_FLASH   = -1,     /* the store could not be read or written */
    NONCE_ERR_NO_KEY  = -2,     /* nothing saved yet: a new key is needed */
    NONCE_ERR_KEY_ID  = -3,     /* key id not larger than the current one */
    NONCE_ERR_LEN     = -4,     /* nonce shorter than NONCE_MIN_LEN */
    NONCE_ERR_USED_UP = -5,     /* every counter value used with this key */
};

typedef struct {
    uint64_t next;      /* next counter value */
    uint32_t key_id;    /* id of the current key */
    uint32_t sender;    /* sender id of this device */
    uint8_t has_key;
} nonce_t;

/* Mounts the store and resumes after the saved value, if there is one. */
int nonce_init(nonce_t *n, uint32_t sender);

/* Starts a new key; its id must be larger than the current one. */
int nonce_new_key(nonce_t *n, uint32_t key_id);

/* Writes the next nonce of len bytes, saving the counter first when needed. */
int nonce_next(nonce_t *n, uint8_t *nonce, size_t len);

/* Flash address of the saved record, for tests (UINT32_MAX if none). */
uint32_t nonce_record_addr(void);

#ifdef __cplusplus
}
#endif

#endif /* NONCE_H */
