# Energy of a secured message on a Cortex-M3 sensor node

Firmware, measurement scripts and data of the article "Energy Cost of Securing Messages on
Low-Power IEEE 802.15.4 Nodes: A Multi-Node Testbed Study of Authenticated Encryption, Key
Rotation, and Radio Settings" (under review).

The measurements ran on the M3 nodes of the FIT IoT-LAB testbed in Grenoble: STM32F103
(Cortex-M3 at 72 MHz), AT86RF231 radio, power measured by the testbed (INA226).

## Contents

- `firmware/`: RIOT applications for the `iotlab-m3` board.
  - `campaign_radio`: part A, the message campaign. Each configuration (7 profiles x 3
    payload classes x 4 radio settings) runs in a loop on a sensor node that sends to its
    gateway node. Built with `T3=1`: the loops on links of every quality (link test T3).
  - `campaign_crypto`: part B, the crypto campaign: each crypto action alone, the radio asleep.
  - `crypto_bench`: clock cycles of each crypto operation (DWT cycle counter).
  - `link_traces`: probe frames between a sensor and its gateway, at three TX powers and two
    frame lengths (link tests T1 and T2; built with `KINDS=1`, the kinds test).
  - `stop_bench` and `wake_bench`: the board in STOP mode, and the cost of one wake-up from it.
  - `common/`: the modules they share: one AEAD interface (`aead`), the light and full key
    rotations (`ratchet`, `full_rotation`), the nonce counter kept in flash (`nonce`),
    anti-replay (`replay`), the radio link (`radio_link`), the masks of the masked Ascon
    (`mask_pool`), the message sizes (`msg_params`), and copies of ascon-c and cortexm-AES,
    each with a README that gives its source and license.
- `scripts/`: the runs on IoT-LAB (`run_*.sh`) and the analysis (Python). The top of each
  script says what it reads, what it writes and how to call it.
- `data/`: the tables the numbers of the article come from (below).
- `config/`: message sizes, radio settings and measurement lengths (`default.yaml`), and the
  IoT-LAB radio profile of the channel survey.

| Profile | AEAD | New key every | Full rotation every |
|---|---|---|---|
| P1 | AES-128-CCM | 1000 messages | 24 h |
| P2 | Ascon-AEAD128 | 1000 messages | 24 h |
| P3 | Ascon-AEAD128 | 100 messages | 24 h |
| P4 | ChaCha20-Poly1305 | 100 messages | 24 h |
| P5 | AES-256-CCM | 100 messages | 24 h |
| P6 | Ascon-AEAD128, masked | 100 messages | 24 h |
| P7 | ChaCha20-Poly1305 | 1000 messages | 5 min |

Radio settings: R1 +3 dBm, R2 0 dBm, R3 0 dBm with 4 messages per radio wake-up, R4 -7 dBm
with 8. Payload classes (message + associated data): small 16 + 25 bytes, medium 80 + 25,
large 1224 + 40.
 
 

## Data

| File | Content |
|---|---|
| `part_a_runs.csv` | part A: energy and time of one message for each configuration and sensor node (23 nodes) |
| `part_b_riot_aes.csv`, `part_b_cm3_aes.csv` | part B: energy of each crypto action, with RIOT's AES and with the assembly AES |
| `costs.csv` | cost of one message for each configuration, with its 95 % interval and its parts (crypto, rotation, radio) |
| `costs_parts.csv` | the costs that are not per message: each crypto action alone, the full rotation exchange, the counter save, the idle power |
| `radio_try_costs.csv` | cost of one radio try, by setting and frame length |
| `link_traces.csv.gz` | the 24-hour traces of 24 links, one line per link and window of about a minute |
| `link_cost_check.csv` | the cost model against the T3 loops |
| `stop_power.txt`, `wake_fit.txt` | power in STOP mode; energy of one wake-up |

The raw power traces and serial logs (several gigabytes) are not in this repository. In
`link_traces.csv.gz`, times count from the start of the recording, with the local time of day.

## License

MIT (see `LICENSE`), except the copies of ascon-c in `firmware/common/ascon_*` (CC0 1.0) and
of cortexm-AES in `firmware/common/aes_cm3` (MIT, its own license file). RIOT and its
packages (Monocypher, TinyCrypt, FlashDB) are downloaded at build time, under their own
licenses.

The measurements were made on the FIT IoT-LAB testbed (https://www.iot-lab.info). The
reference to cite will be added once the article is published.
