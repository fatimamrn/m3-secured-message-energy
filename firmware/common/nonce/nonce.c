#include <stdbool.h>
#include <string.h>

#include "board.h"
#include "mtd.h"
#include "mutex.h"
#include "flashdb.h"

#include "msg_params.h"
#include "nonce.h"

/* K and F of RFC 8613 appendix B.1.1 */
#define SAVE_EVERY      MSG_NONCE_SAVE_EVERY
#define SAFETY          SAVE_EVERY

#if SAVE_EVERY < 1
#error "MSG_NONCE_SAVE_EVERY must be at least 1"
#endif

#define RECORD_NAME     "nonce"

/* what the flash keeps */
typedef struct {
    uint32_t key_id;
    uint32_t saved;     /* last counter value saved, a multiple of K */
} record_t;

/* RIOT's FlashDB port (pkg/flashdb/mtd), declared the same way in its test */
extern void fdb_mtd_init(mtd_dev_t *mtd);

static struct fdb_kvdb _db;
static mutex_t _db_mutex = MUTEX_INIT;
static bool _ready;

static void _lock(fdb_db_t db)
{
    mutex_lock(db->user_data);
}

static void _unlock(fdb_db_t db)
{
    mutex_unlock(db->user_data);
}

static void _put_be32(uint8_t *buf, uint32_t v)
{
    buf[0] = v >> 24;
    buf[1] = v >> 16;
    buf[2] = v >> 8;
    buf[3] = v;
}

/* same steps as RIOT's tests/pkg/flashdb_mtd */
static int _mount(void)
{
    struct fdb_default_kv no_defaults = { .kvs = NULL, .num = 0 };
    uint32_t sec_size;

    fdb_mtd_init(MTD_0);
    sec_size = MTD_0->pages_per_sector * MTD_0->page_size;
    fdb_kvdb_control(&_db, FDB_KVDB_CTRL_SET_LOCK, (void *)(uintptr_t)_lock);
    fdb_kvdb_control(&_db, FDB_KVDB_CTRL_SET_UNLOCK, (void *)(uintptr_t)_unlock);
    fdb_kvdb_control(&_db, FDB_KVDB_CTRL_SET_SEC_SIZE, &sec_size);
    if (fdb_kvdb_init(&_db, "nonce", FAL_PART0_LABEL, &no_defaults, &_db_mutex) != FDB_NO_ERR) {
        return NONCE_ERR_FLASH;
    }
    _ready = true;
    return NONCE_OK;
}

int nonce_init(nonce_t *n, uint32_t sender)
{
    record_t rec;
    struct fdb_blob blob;

    memset(n, 0, sizeof(*n));
    n->sender = sender;
    if (!_ready && _mount() != NONCE_OK) {
        return NONCE_ERR_FLASH;
    }
    if (fdb_kv_get_blob(&_db, RECORD_NAME, fdb_blob_make(&blob, &rec, sizeof(rec))) == 0) {
        /* nothing saved: wait for a new key */
        return NONCE_OK;
    }
    if (blob.saved.len != sizeof(rec)) {
        return NONCE_ERR_FLASH;
    }
    /* go past anything that may have been used before the reboot */
    n->key_id = rec.key_id;
    n->next = (uint64_t)rec.saved + SAVE_EVERY + SAFETY;
    n->has_key = 1;
    return NONCE_OK;
}

int nonce_new_key(nonce_t *n, uint32_t key_id)
{
    if (!_ready) {
        return NONCE_ERR_FLASH;
    }
    /* never back to zero with the same key */
    if (n->has_key && key_id <= n->key_id) {
        return NONCE_ERR_KEY_ID;
    }
    n->key_id = key_id;
    n->next = 0;        /* a multiple of K, so it is saved before its first use */
    n->has_key = 1;
    return NONCE_OK;
}

int nonce_next(nonce_t *n, uint8_t *nonce, size_t len)
{
    uint32_t ctr;

    if (len < NONCE_MIN_LEN) {
        return NONCE_ERR_LEN;
    }
    if (!n->has_key) {
        return NONCE_ERR_NO_KEY;
    }
    if (n->next > UINT32_MAX) {
        return NONCE_ERR_USED_UP;
    }
    ctr = (uint32_t)n->next;
    /* save before use (RFC 8613 appendix B.1.1) */
    if (ctr % SAVE_EVERY == 0) {
        record_t rec = { .key_id = n->key_id, .saved = ctr };
        struct fdb_blob blob;

        if (fdb_kv_set_blob(&_db, RECORD_NAME, fdb_blob_make(&blob, &rec, sizeof(rec)))
            != FDB_NO_ERR) {
            return NONCE_ERR_FLASH;
        }
    }
    memset(nonce, 0, len - NONCE_MIN_LEN);
    _put_be32(nonce + len - NONCE_MIN_LEN, n->sender);
    _put_be32(nonce + len - NONCE_COUNTER_LEN, ctr);
    n->next++;
    return NONCE_OK;
}

uint32_t nonce_record_addr(void)
{
    struct fdb_kv kv;

    if (!_ready || fdb_kv_get_obj(&_db, RECORD_NAME, &kv) == NULL) {
        return UINT32_MAX;
    }
    return kv.addr.start;
}
