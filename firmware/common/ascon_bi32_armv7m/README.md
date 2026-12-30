# ascon_bi32_armv7m

Ascon-AEAD128 (NIST SP 800-232), speed-optimized and bit-interleaved for ARMv7-M, as a RIOT module.

- Source: [ascon-c](https://github.com/ascon/ascon-c), commit `446347f21b209f3921c65ece70027c366cbe1693`,
  folder `crypto_aead/asconaead128/bi32_armv7m`, plus `tests/crypto_aead.h`.
- License: CC0 1.0, like ascon-c.
- Those files are copied without any change.
- ascon-c also has an `armv7m` version (not included here): bi32_armv7m was the faster of the
  two on the M3.

Check that the copy is unchanged:

```bash
P=~/tools/ascon-c/crypto_aead/asconaead128/bi32_armv7m
for f in $(cd "$P" && ls *.c *.h); do cmp "$f" "$P/$f"; done
cmp crypto_aead.h ~/tools/ascon-c/tests/crypto_aead.h
```
