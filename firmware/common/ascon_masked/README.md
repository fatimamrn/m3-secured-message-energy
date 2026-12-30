# ascon_masked

Masked Ascon-AEAD128 (NIST SP 800-232) as a RIOT module.

- Source: [ascon-c](https://github.com/ascon/ascon-c), commit `446347f21b209f3921c65ece70027c366cbe1693`,
  folder `crypto_aead/asconaead128/protected_bi32_armv6_leveled`, plus `tests/crypto_aead.h`.
- License: CC0 1.0, like ascon-c.
- Those files are copied without any change.
- `randombytes.h` is ours. The ascon-c test version (`tests/randombytes.h`) uses `rand()`; here the masks
  come from the `mask_pool` module: one Fortuna request of 96 bytes per operation (RIOT's
  `random_bytes()` would make one request per 4 bytes).
- The `Makefile` builds the code with every global name prefixed by `ascon_masked_`, because the fast
  Ascon modules use some of the same names. Call it through `ascon_masked.h`.
- The `Makefile` also keeps this module at `-Os` whatever the rest of the firmware uses: the ascon-c
  README warns that the compiler may combine shares.
- Default shares (`api.h`): the key is split in 2 shares, the data is not masked.
- The code uses ARM inline assembly, so it does not build for `native`.

Check that the copy is unchanged:

```bash
P=~/tools/ascon-c/crypto_aead/asconaead128/protected_bi32_armv6_leveled
for f in $(cd "$P" && ls *.c *.h); do cmp "$f" "$P/$f"; done
cmp crypto_aead.h ~/tools/ascon-c/tests/crypto_aead.h
```
