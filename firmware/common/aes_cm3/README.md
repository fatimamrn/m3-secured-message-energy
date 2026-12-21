# aes_cm3: AES in Cortex-M3 assembly for RIOT's CCM mode

Used when a firmware is built with `AES_IMPL=cm3` (firmware/common/aead/Makefile.dep). The default, `AES_IMPL=riot`, keeps RIOT's own AES, used in every run made without `AES_IMPL=cm3`.

## Source

- Code: cortexm-AES by Jan Oleksiewicz, https://github.com/jnk0le/cortexm-AES, commit 67ffb066a7446437936facd9b8150ca65a879d8b, MIT license (LICENSE.cortexm-AES).
- The CM3_1T code says it is "originally based on" the AES of Peter Schwabe and Ko Stoffelen, "All the AES You Need on Cortex-M3 and M4", SAC 2016 (https://github.com/Ko-/aes-armcortexm, CC0).
- Copied without any change (sha256 in vendor_sha256.txt):
  - CM3_1T_AES128_keyschedule_enc.S and CM3_1T_AES256_keyschedule_enc.S;
  - CM3_1T_AES128_encrypt_unrolled.S and CM3_1T_AES256_encrypt_unrolled.S;
  - CM3_1T_AES_encrypt.S (rounds in a loop; not called by aes_cm3.c, kept to compare);
  - aes/target/CM3_1T/CM3_1T_AES_common.inc;
  - lookup_tables.c (only AES_Te2 is used; the linker drops the other tables).

## Our code

aes_cm3.c and aes_cm3.h: the RIOT cipher interface (init = key expansion, encrypt = one block), described at the top of aes_cm3.c.

## Notes from the cortexm-AES documentation (doc/aes/CM3_CM4_details.md)

- The T-table must sit in SRAM without wait states. `AES_Te2` is in `.data`, so in SRAM on the STM32F103.
- Cycles published for the STM32F1, with 0 or 2 flash wait states:
  - AES-128 key schedule: 302 / 354;
  - AES-256 key schedule: 378 / 485;
  - one AES-128 block, unrolled: 599 / 769;
  - one AES-256 block, unrolled: 819 / 1058.
- The M3 at 72 MHz runs its flash with 2 wait states.
