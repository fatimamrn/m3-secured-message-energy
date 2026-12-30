#include <stdbool.h>
#include <string.h>

#include "crypto/helper.h"
#include "fortuna/fortuna.h"
#include "random.h"

#include "mask_pool.h"

/*
 * A Fortuna state of its own: the state behind random_bytes() is private to RIOT
 * (static in sys/random/fortuna.c), and only fortuna_random_data() on a state gives
 * many bytes in one request.
 */
static fortuna_state_t state;
static bool seeded;
static uint8_t pool[MASK_POOL_BYTES];
/* bytes not given yet, at the end of the pool */
static size_t left;

static void refill(void)
{
    if (!seeded) {
        fortuna_seed_t seed;

        /* random_bytes() is RIOT's Fortuna, seeded from the radio in our firmwares */
        random_bytes(seed, sizeof(seed));
        fortuna_init(&state);
        /* reseeds the generator, then writes new bytes over seed (RIOT's API) */
        fortuna_update_seed(&state, &seed);
        crypto_secure_wipe(seed, sizeof(seed));
        seeded = true;
    }
    if (fortuna_random_data(&state, pool, sizeof(pool)) != 0) {
        /* cannot happen once seeded with 96 bytes asked; the bytes still come from
         * RIOT's Fortuna, only more slowly */
        random_bytes(pool, sizeof(pool));
    }
    left = sizeof(pool);
}

void mask_pool_get(uint8_t *out, size_t len)
{
    while (len > 0) {
        if (left == 0) {
            refill();
        }
        size_t n = (len < left) ? len : left;
        uint8_t *from = pool + sizeof(pool) - left;

        memcpy(out, from, n);
        crypto_secure_wipe(from, n);
        out += n;
        len -= n;
        left -= n;
    }
}
