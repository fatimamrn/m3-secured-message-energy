"""Cost and delivery of one message on an imperfect link (step T4 of the link tests).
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
