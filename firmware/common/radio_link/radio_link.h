/*
 * Radio link of the firmwares on the M3: IEEE 802.15.4 frames sent and received through
 * RIOT's radio HAL, as RIOT's own test tests/net/ieee802154_hal does. The AT86RF231 does
 * CSMA-CA, retransmissions and acknowledgements itself (its extended operating mode).
 *
 * RIOT's network stack is not used on purpose: its "sleep" (NETOPT_STATE_SLEEP) only
 * turns the receiver off and leaves the PLL on, while the HAL's off() puts the chip in
 * SLEEP. Batching saves energy through fewer radio wake-ups, so the radio
 * must really sleep between two batches.
 *
 * A message longer than one frame is cut into fragments as RFC 4944 section 5.3 does.
 */
#ifndef RADIO_LINK_H
#define RADIO_LINK_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* datagram_size is an 11-bit field (RFC 4944 section 5.3) */
#define RADIO_LINK_MAX_MSG  2047

/* RFC 4944 section 5.3: first and next fragment headers */
#define RADIO_LINK_FRAG1        0xc0    /* 11000xxx */
#define RADIO_LINK_FRAGN        0xe0    /* 11100xxx */
#define RADIO_LINK_FRAG1_LEN    4
#define RADIO_LINK_FRAGN_LEN    5

typedef enum {
    RADIO_LINK_SLEEP,       /* chip asleep (HAL off) */
    RADIO_LINK_TRX_OFF,     /* awake, receiver and PLL off */
    RADIO_LINK_TX_ON,       /* PLL on, ready to send: where NETOPT_STATE_SLEEP leaves it */
    RADIO_LINK_RX_ON,       /* listening, ACKs sent by the chip */
} radio_link_state_t;

typedef struct {
    unsigned frames;        /* frames handed to the radio, fragments included */
    unsigned no_ack;        /* frames still without ACK after the retransmissions */
    unsigned busy;          /* frames not sent because CSMA-CA found the channel busy */
    unsigned retrans;       /* retransmissions, only if radio_link_has_retrans_info() */
} radio_link_stats_t;

/* payload of one received data frame (MAC header removed) with its RSSI in dBm,
 * called from the event thread */
typedef void (*radio_link_rx_cb_t)(const uint8_t *payload, size_t len, int16_t rssi_dbm,
                                   uint8_t lqi);

/*
 * Start the radio with the MAC settings RIOT's own MAC layer programs at start
 * (sys/net/link_layer/ieee802154/submac.c). Node addresses come from node_id: short
 * address 0x00 node_id, EUI-64 02:00:00:00:00:00:00:node_id (locally administered).
 * addr_len: address length put in each frame, 8 or 2. The radio is left in TRX_OFF.
 */
int radio_link_init(uint8_t node_id, uint8_t addr_len);

/* TX power in dBm, through the same RIOT table as NETOPT_TX_POWER; the radio must be awake */
int radio_link_set_power(int8_t dbm);

/* IEEE 802.15.4 channel, 11 to 26 (RIOT's default, 26, until this is called); the radio
 * must be awake; the TX power is kept */
int radio_link_set_channel(uint8_t channel);

void radio_link_set_state(radio_link_state_t state);

/* one register of the AT86RF231, to check what the radio really uses; radio awake */
uint8_t radio_link_reg(uint8_t reg);

/* payload room of one frame, after the MAC header and the FCS */
size_t radio_link_room(void);

/* 1 if the radio reports its retransmissions: RIOT says only the AT86RF232 and AT86RF233
 * have the counter (drivers/include/at86rf2xx.h), so not the M3's AT86RF231 */
int radio_link_has_retrans_info(void);

/* send one message to node dst_id, cut as RFC 4944 when needed; radio awake.
 * Returns 0 when every frame got its ACK; the rest of a message is not sent after a loss */
int radio_link_send(uint8_t dst_id, const uint8_t *msg, size_t len, radio_link_stats_t *st);

/* send one frame (at most radio_link_room() bytes) to node dst_id without asking for an
 * ACK: CSMA-CA, then one transmission, no retransmission. Returns 0 once sent, -EBUSY
 * when CSMA-CA found the channel busy. For link quality probes */
int radio_link_send_noack(uint8_t dst_id, const uint8_t *data, size_t len,
                          radio_link_stats_t *st);

/* listen with automatic ACKs and give each data frame to cb */
void radio_link_listen(radio_link_rx_cb_t cb);

#ifdef __cplusplus
}
#endif

#endif /* RADIO_LINK_H */
