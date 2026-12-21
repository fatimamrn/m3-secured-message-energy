#ifndef RANDOMBYTES_H_
#define RANDOMBYTES_H_

#include <stddef.h>
#include <stdint.h>

#include "forceinline.h"
#include "mask_pool.h"

/* masks come from Fortuna, one request per operation (mask_pool.c) */
forceinline void randombytes(unsigned char* x, unsigned long long len) {
  mask_pool_get((uint8_t*)x, (size_t)len);
}

#endif /* RANDOMBYTES_H_ */
