/*
 * NIST API of the masked Ascon under the names it is built with: every global name of
 * this module carries the ascon_masked_ prefix (see Makefile), so it links next to the
 * fast Ascon.
 */

#ifndef ASCON_MASKED_H
#define ASCON_MASKED_H

int ascon_masked_crypto_aead_encrypt(unsigned char *c, unsigned long long *clen,
                                     const unsigned char *m, unsigned long long mlen,
                                     const unsigned char *ad, unsigned long long adlen,
                                     const unsigned char *nsec, const unsigned char *npub,
                                     const unsigned char *k);

int ascon_masked_crypto_aead_decrypt(unsigned char *m, unsigned long long *mlen,
                                     unsigned char *nsec, const unsigned char *c,
                                     unsigned long long clen, const unsigned char *ad,
                                     unsigned long long adlen, const unsigned char *npub,
                                     const unsigned char *k);

#endif /* ASCON_MASKED_H */
