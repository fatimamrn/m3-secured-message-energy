"""Cost and delivery of one message on an imperfect link (step T4 of the link tests).

The radio of the M3 (AT86RF231) sends each frame at most TRIES = 5 times (RIOT's
CONFIG_IEEE802154_DEFAULT_MAX_FRAME_RETRANS = 4 retries) until its ACK comes back, and the
link layer of the firmware (firmware/common/radio_link) stops a message at its first
frame that never got an ACK. With p the success of one try (frame received and its ACK
back; 1/p is the expected transmission count of De Couto et al. 2005, here cut at 5) and
independent tries:
- a frame gets its ACK with s = 1 - (1 - p)^5, after a mean of s / p tries (5 if p = 0);
- a message of n frames tries a mean of F = (1 - s^n) / (1 - s) frames (n if s = 1), and
  all its frames get their ACK with probability s^n;
- its energy is the energy on a perfect link (data/costs.csv) minus its n
  first tries there, plus what its tries cost on this link, each try that gets its ACK
  costing e_ok and each failed try (it waits for an ACK that does not come) e_fail:
      E(p) = E_perfect - n e_ok + F (s e_ok + (s / p - s) e_fail)
  and the same for its time with t_ok and t_fail. At p = 1 this gives E_perfect, at p = 0
  (one frame tried 5 times, then the message is given up) E_perfect - n e_ok + 5 e_fail.
e_ok, e_fail, t_ok and t_fail depend on the radio setting and the frame length; step T3
measured them (data/radio_try_costs.csv, written by scripts/t4_outputs.py).

The link traces of T2 (data/link_traces.csv.gz) give, minute by minute, the
delivery of probes sent without ACK from the sensor to the gateway, at the three TX powers
and two frame lengths. try_success() turns a line of them into p for a radio setting and
a payload class: the forward delivery at the setting's power and the class's frame length,
times the delivery of the ACK. T2 measured one direction only, so the ACK (5 bytes, sent
by the gateway at 0 dBm, RIOT's default) is given the delivery of the shortest probe at
0 dBm on the same link: a stand-in that ignores asymmetric links.
"""
TRIES = 5
ROOM = 104                      # payload bytes of one frame (long addresses, radio_link_room())
# radio settings of firmware/common/msg_params/msg_params.h: probe power column of the
# traces and batch; payload classes: frame length column of the traces
SETTINGS = {"R1": ("+3dBm", 1), "R2": ("0dBm", 1), "R3": ("0dBm", 4), "R4": ("-7dBm", 8)}
CLASS_FRAME = {"small": "40B", "medium": "104B", "large": "104B"}
ACK_PROBE = ("0dBm", "40B")


def frames(sealed, room=ROOM):
    """Frames of a sealed message of `sealed` bytes, cut as RFC 4944 section 5.3 does in
    firmware/common/radio_link (4- and 5-byte fragment headers, data in units of 8 bytes)."""
    if sealed <= room:
        return 1
    first, step = (room - 4) & ~7, (room - 5) & ~7
    return 1 + -(-(sealed - first) // step)


def frame(p, tries=TRIES):
    """Success of a frame (it gets its ACK) and mean number of tries of a frame that is tried."""
    if p <= 0:
        return 0.0, float(tries)
    if p >= 1:
        return 1.0, 1.0
    s = 1 - (1 - p) ** tries
    return s, s / p


def message(p, n, tries=TRIES):
    """Frames tried, tries of the whole message, and the probability that all its n frames
    get their ACK (a frame may also be received while its ACK is lost)."""
    s, t = frame(p, tries)
    f = float(n) if s >= 1 else (1 - s ** n) / (1 - s)
    return f, f * t, s ** n


def cost(perfect, p, n, ok, fail, tries=TRIES):
    """Energy (or time) of one message of n frames: perfect = its value on a perfect link,
    ok = cost of a try that gets its ACK, fail = cost of a failed try."""
    s, t = frame(p, tries)
    f, _, _ = message(p, n, tries)
    return perfect - n * ok + f * (s * ok + (t - s) * fail)


def delivery(row, power, length):
    """Delivery of the probes of one line of the link traces at a power and frame length
    (nan when none was sent)."""
    sent = float(row[f"sent_{power}_{length}"])
    return float(row[f"received_{power}_{length}"]) / sent if sent > 0 else float("nan")


def try_success(row, setting, cls):
    """p for a radio setting (R1 to R4) and a payload class (small, medium, large) from one
    line of the link traces: forward delivery times the stand-in for the ACK's delivery."""
    return delivery(row, SETTINGS[setting][0], CLASS_FRAME[cls]) * delivery(row, *ACK_PROBE)
