# The fast Ascon modules define some of the same global names (crypto_aead_encrypt,
# ascon_encrypt, B, constants...). The masked code is built with every global name it
# defines prefixed by ascon_masked_, so both can sit in one firmware while the copied
# sources stay unchanged. List taken with arm-none-eabi-nm on the compiled module.
MASKED_GLOBALS = B FROMBI P1 P2 TOBI ascon_adata ascon_decrypt ascon_encrypt ascon_final \
  ascon_initaead ascon_iszero ascon_level_adata ascon_level_final ascon_settag ascon_xortag \
  combine_shares combine_shares_decrypt combine_shares_encrypt constants \
  crypto_aead_decrypt crypto_aead_decrypt_shared crypto_aead_encrypt crypto_aead_encrypt_shared \
  generate_shares generate_shares_decrypt generate_shares_encrypt
CFLAGS += $(foreach name,$(MASKED_GLOBALS),-D$(name)=ascon_masked_$(name))

# Always -Os, whatever the rest of the firmware uses: the ascon-c README warns that the
# compiler may combine shares and that the masked output is very sensitive to compiler
# changes; this module was checked with -Os, RIOT's default. GCC keeps the last -O given.
CFLAGS += -Os

include $(RIOTBASE)/Makefile.base
