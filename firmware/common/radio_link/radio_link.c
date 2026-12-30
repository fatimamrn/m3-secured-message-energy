#include <errno.h>
#include <string.h>

#include "at86rf2xx.h"
#include "at86rf2xx_internal.h"
#include "at86rf2xx_params.h"
#include "byteorder.h"
#include "event/thread.h"
#include "mutex.h"
#include "net/eui64.h"
#include "net/ieee802154.h"
#include "net/ieee802154/radio.h"

#include "radio_link.h"

static at86rf2xx_bhp_ev_t _bhp;
static ieee802154_dev_t _hal;
/* locked until the radio reports the end of a transmission */
static mutex_t _tx_done = MUTEX_INIT_LOCKED;
static radio_link_state_t _state = RADIO_LINK_SLEEP;
static radio_link_rx_cb_t _rx_cb;
static uint8_t _addr_len, _seq;
/* kept so that a change of one does not reset the other */
static uint8_t _channel = CONFIG_IEEE802154_DEFAULT_CHANNEL;
static int8_t _power = CONFIG_IEEE802154_DEFAULT_TXPOWER;
static uint16_t _tag;
static size_t _room;
static uint8_t _own[IEEE802154_LONG_ADDRESS_LEN];

/* node address in network byte order, as ieee802154_set_frame_hdr() wants it */
static void _addr_of(uint8_t node_id, uint8_t *addr)
{
    if (_addr_len == IEEE802154_LONG_ADDRESS_LEN) {
        static const uint8_t prefix[7] = { 0x02, 0, 0, 0, 0, 0, 0 };
        memcpy(addr, prefix, sizeof(prefix));
        addr[7] = node_id;
    }
    else {
        addr[0] = 0;
        addr[1] = node_id;
    }
}

/* read the frame once the chip is no longer busy (it may still be sending its ACK),
 * then listen again, as RIOT's SubMAC does */
static void _rx_handler(event_t *ev)
{
    (void)ev;
    uint8_t frame[IEEE802154_FRAME_LEN_MAX];
    ieee802154_rx_info_t info;

    while (ieee802154_radio_set_idle(&_hal, false) < 0) {}
    int len = ieee802154_radio_read(&_hal, frame, sizeof(frame), &info);
    ieee802154_radio_set_rx(&_hal);
    if (len <= 0 || _rx_cb == NULL
        || (frame[0] & IEEE802154_FCF_TYPE_MASK) != IEEE802154_FCF_TYPE_DATA) {
        return;
    }
    int hdr = ieee802154_get_frame_hdr_len(frame);
    if (hdr > 0 && hdr < len) {
        /* the at86rf2xx driver stores RSSI_BASE_VAL + ED, already in dBm (datasheet
         * section 8.4.3), in this byte, not the HAL's value counted from -174 dBm */
        _rx_cb(frame + hdr, len - hdr, (int8_t)info.rssi, info.lqi);
    }
}

static void _crc_handler(event_t *ev)
{
    (void)ev;
    while (ieee802154_radio_set_idle(&_hal, false) < 0) {}
    ieee802154_radio_read(&_hal, NULL, 0, NULL);
    ieee802154_radio_set_rx(&_hal);
}

static event_t _rx_ev = { .handler = _rx_handler };
static event_t _crc_ev = { .handler = _crc_handler };

static void _hal_cb(ieee802154_dev_t *dev, ieee802154_trx_ev_t status)
{
    (void)dev;
    switch (status) {
    case IEEE802154_RADIO_CONFIRM_TX_DONE:
        mutex_unlock(&_tx_done);
        break;
    case IEEE802154_RADIO_INDICATION_RX_DONE:
        event_post(EVENT_PRIO_HIGHEST, &_rx_ev);
        break;
    case IEEE802154_RADIO_INDICATION_CRC_ERROR:
        event_post(EVENT_PRIO_HIGHEST, &_crc_ev);
        break;
    default:
        break;
    }
}

static void _on(void)
{
    ieee802154_radio_request_on(&_hal);
    while (ieee802154_radio_confirm_on(&_hal) == -EAGAIN) {}
}

int radio_link_init(uint8_t node_id, uint8_t addr_len)
{
    if (addr_len != IEEE802154_LONG_ADDRESS_LEN && addr_len != IEEE802154_SHORT_ADDRESS_LEN) {
        return -EINVAL;
    }
    _addr_len = addr_len;

    at86rf2xx_init_event(&_bhp, &at86rf2xx_params[0], &_hal, EVENT_PRIO_HIGHEST);
    _hal.cb = _hal_cb;
    _on();
    _state = RADIO_LINK_TRX_OFF;
    ieee802154_radio_set_frame_filter_mode(&_hal, IEEE802154_FILTER_ACCEPT);

    /* the chip answers ACKs for both of its addresses */
    uint8_t own_short[IEEE802154_SHORT_ADDRESS_LEN] = { 0, node_id };
    uint8_t own_long[IEEE802154_LONG_ADDRESS_LEN] = { 0x02, 0, 0, 0, 0, 0, 0, node_id };
    network_uint16_t short_addr;
    eui64_t long_addr;
    uint16_t pan = CONFIG_IEEE802154_DEFAULT_PANID;
    memcpy(&short_addr, own_short, sizeof(short_addr));
    memcpy(&long_addr, own_long, sizeof(long_addr));
    if (ieee802154_radio_config_addr_filter(&_hal, IEEE802154_AF_SHORT_ADDR, &short_addr) < 0
        || ieee802154_radio_config_addr_filter(&_hal, IEEE802154_AF_EXT_ADDR, &long_addr) < 0
        || ieee802154_radio_config_addr_filter(&_hal, IEEE802154_AF_PANID, &pan) < 0) {
        return -EIO;
    }
    _addr_of(node_id, _own);

    /* the values RIOT's SubMAC programs at start: default channel and power, CCA
     * threshold, frame retransmissions and CSMA-CA (submac.c) */
    ieee802154_phy_conf_t conf = { .phy_mode = CONFIG_IEEE802154_DEFAULT_PHY_MODE,
                                   .channel = _channel, .pow = _power };
    const ieee802154_csma_be_t be = { .min = CONFIG_IEEE802154_DEFAULT_CSMA_CA_MIN_BE,
                                      .max = CONFIG_IEEE802154_DEFAULT_CSMA_CA_MAX_BE };
    if (ieee802154_radio_config_phy(&_hal, &conf) < 0
        || ieee802154_radio_set_cca_threshold(&_hal, CONFIG_IEEE802154_CCA_THRESH_DEFAULT) < 0
        || ieee802154_radio_set_frame_retrans(&_hal, CONFIG_IEEE802154_DEFAULT_MAX_FRAME_RETRANS) < 0
        || ieee802154_radio_set_csma_params(&_hal, &be, CONFIG_IEEE802154_DEFAULT_CSMA_CA_RETRIES) < 0) {
        return -EIO;
    }

    /* payload room: the frame holds at most 127 bytes, MAC header and FCS included */
    uint8_t mhr[IEEE802154_MAX_HDR_LEN];
    le_uint16_t lpan = byteorder_btols(byteorder_htons(CONFIG_IEEE802154_DEFAULT_PANID));
    size_t mhr_len = ieee802154_set_frame_hdr(mhr, _own, _addr_len, _own, _addr_len, lpan, lpan,
                                              IEEE802154_FCF_TYPE_DATA | IEEE802154_FCF_ACK_REQ, 0);
    if (mhr_len == 0) {
        return -EINVAL;
    }
    _room = IEEE802154_FRAME_LEN_MAX - IEEE802154_FCS_LEN - mhr_len;
    return 0;
}

int radio_link_set_power(int8_t dbm)
{
    ieee802154_phy_conf_t conf = { .phy_mode = CONFIG_IEEE802154_DEFAULT_PHY_MODE,
                                   .channel = _channel, .pow = dbm };

    if (_state == RADIO_LINK_SLEEP) {
        return -ENETDOWN;
    }
    int res = ieee802154_radio_config_phy(&_hal, &conf);
    if (res == 0) {
        _power = dbm;
    }
    return res;
}

int radio_link_set_channel(uint8_t channel)
{
    ieee802154_phy_conf_t conf = { .phy_mode = CONFIG_IEEE802154_DEFAULT_PHY_MODE,
                                   .channel = channel, .pow = _power };

    if (channel < IEEE802154_CHANNEL_MIN || channel > IEEE802154_CHANNEL_MAX) {
        return -EINVAL;
    }
    if (_state == RADIO_LINK_SLEEP) {
        return -ENETDOWN;
    }
    int res = ieee802154_radio_config_phy(&_hal, &conf);
    if (res == 0) {
        _channel = channel;
    }
    return res;
}

void radio_link_set_state(radio_link_state_t state)
{
    if (state == _state) {
        return;
    }
    switch (state) {
    case RADIO_LINK_SLEEP:
        ieee802154_radio_off(&_hal);
        break;
    case RADIO_LINK_TRX_OFF:
        /* the HAL reaches TRX_OFF only on the way out of SLEEP */
        if (_state != RADIO_LINK_SLEEP) {
            ieee802154_radio_off(&_hal);
        }
        _on();
        break;
    case RADIO_LINK_TX_ON:
        if (_state == RADIO_LINK_SLEEP) {
            _on();
        }
        while (ieee802154_radio_set_idle(&_hal, false) < 0) {}
        break;
    case RADIO_LINK_RX_ON:
        if (_state == RADIO_LINK_SLEEP) {
            _on();
        }
        ieee802154_radio_set_rx(&_hal);
        break;
    }
    _state = state;
}

uint8_t radio_link_reg(uint8_t reg)
{
    return at86rf2xx_reg_read(&_bhp.dev, reg);
}

size_t radio_link_room(void)
{
    return _room;
}

int radio_link_has_retrans_info(void)
{
    return ieee802154_radio_has_frame_retrans_info(&_hal);
}

/* one frame: MAC header, then an optional fragment header, then the data; without
 * ACK_REQ in fcf, the chip sends the frame once after CSMA-CA and waits for no ACK */
static int _send_frame_fcf(uint8_t fcf, const uint8_t *dst, const uint8_t *frag,
                           size_t frag_len, const uint8_t *data, size_t data_len,
                           radio_link_stats_t *st)
{
    uint8_t mhr[IEEE802154_MAX_HDR_LEN];
    le_uint16_t pan = byteorder_btols(byteorder_htons(CONFIG_IEEE802154_DEFAULT_PANID));
    ieee802154_tx_info_t info = { 0 };

    size_t mhr_len = ieee802154_set_frame_hdr(mhr, _own, _addr_len, dst, _addr_len, pan, pan,
                                              fcf, _seq++);
    if (mhr_len == 0) {
        return -EINVAL;
    }
    iolist_t iol_data = { .iol_next = NULL, .iol_base = (void *)data, .iol_len = data_len };
    iolist_t iol_frag = { .iol_next = &iol_data, .iol_base = (void *)frag, .iol_len = frag_len };
    iolist_t iol_mhr = { .iol_next = frag_len ? &iol_frag : &iol_data,
                         .iol_base = mhr, .iol_len = mhr_len };

    /* PLL on and frame into the radio's buffer, as tests/net/ieee802154_hal sends */
    while (ieee802154_radio_request_set_idle(&_hal, false) < 0) {}
    ieee802154_radio_write(&_hal, &iol_mhr);
    while (ieee802154_radio_confirm_set_idle(&_hal) == -EAGAIN) {}
    /* CSMA-CA, sending, waiting for the ACK and retransmitting: done by the chip */
    while (ieee802154_radio_request_transmit(&_hal) == -EBUSY) {}
    mutex_lock(&_tx_done);
    ieee802154_radio_confirm_transmit(&_hal, &info);
    _state = RADIO_LINK_TX_ON;

    st->frames++;
    /* the driver fills retrans only on radios that count them */
    if (ieee802154_radio_has_frame_retrans_info(&_hal) && info.retrans > 0) {
        st->retrans += info.retrans;
    }
    switch (info.status) {
    case TX_STATUS_SUCCESS:
    case TX_STATUS_FRAME_PENDING:
        return 0;
    case TX_STATUS_NO_ACK:
        st->no_ack++;
        return -EHOSTUNREACH;
    default:
        st->busy++;
        return -EBUSY;
    }
}

static int _send_frame(const uint8_t *dst, const uint8_t *frag, size_t frag_len,
                       const uint8_t *data, size_t data_len, radio_link_stats_t *st)
{
    return _send_frame_fcf(IEEE802154_FCF_TYPE_DATA | IEEE802154_FCF_ACK_REQ, dst, frag,
                           frag_len, data, data_len, st);
}

int radio_link_send_noack(uint8_t dst_id, const uint8_t *data, size_t len,
                          radio_link_stats_t *st)
{
    uint8_t dst[IEEE802154_LONG_ADDRESS_LEN];

    if (_state == RADIO_LINK_SLEEP) {
        return -ENETDOWN;
    }
    if (len > _room) {
        return -EMSGSIZE;
    }
    _addr_of(dst_id, dst);
    return _send_frame_fcf(IEEE802154_FCF_TYPE_DATA, dst, NULL, 0, data, len, st);
}

int radio_link_send(uint8_t dst_id, const uint8_t *msg, size_t len, radio_link_stats_t *st)
{
    uint8_t dst[IEEE802154_LONG_ADDRESS_LEN];
    int res;

    if (_state == RADIO_LINK_SLEEP) {
        return -ENETDOWN;
    }
    if (len > RADIO_LINK_MAX_MSG) {
        return -EMSGSIZE;
    }
    _addr_of(dst_id, dst);
    if (len <= _room) {
        return _send_frame(dst, NULL, 0, msg, len, st);
    }

    /* RFC 4944 section 5.3: every fragment but the last carries a multiple of 8 bytes,
     * the offset counts 8-byte units, the tag is the same for all fragments of a message */
    size_t first = (_room - RADIO_LINK_FRAG1_LEN) & ~(size_t)7;
    size_t next = (_room - RADIO_LINK_FRAGN_LEN) & ~(size_t)7;
    uint8_t hdr[RADIO_LINK_FRAGN_LEN] = {
        RADIO_LINK_FRAG1 | (uint8_t)(len >> 8), (uint8_t)len,
        (uint8_t)(_tag >> 8), (uint8_t)_tag, 0
    };

    res = _send_frame(dst, hdr, RADIO_LINK_FRAG1_LEN, msg, first, st);
    hdr[0] = RADIO_LINK_FRAGN | (uint8_t)(len >> 8);
    for (size_t off = first; res == 0 && off < len; off += next) {
        size_t n = (len - off < next) ? len - off : next;
        hdr[4] = (uint8_t)(off / 8);
        res = _send_frame(dst, hdr, RADIO_LINK_FRAGN_LEN, msg + off, n, st);
    }
    _tag++;
    return res;
}

void radio_link_listen(radio_link_rx_cb_t cb)
{
    _rx_cb = cb;
    radio_link_set_state(RADIO_LINK_RX_ON);
}
