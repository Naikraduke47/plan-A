"""Read a bounded SNTP sample without changing system time."""
import socket
import struct
import time


class SlowReply(ValueError):
    pass


def sample(host="time.apple.com"):
    # Discard a slow or missing reply. Never reuse its timestamp or retry
    # a bad echo, a backwards jump or an out-of-bounds clock offset.
    try:
        return measure(host)
    except (SlowReply, TimeoutError):
        return measure(host)


def measure(host):
    epoch = 2208988800
    scale = 1 << 32
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(2)
        sock.connect((host, 123))
        start = time.time()
        stamp = struct.pack("!Q", int((start + epoch) * scale) % (1 << 64))
        sock.send(b"\x23" + bytes(39) + stamp)
        packet = sock.recv(512)
        end = time.time()
    if (len(packet) < 48 or packet[0] >> 6 == 3 or packet[0] & 7 != 4
            or not 1 <= packet[1] <= 15 or packet[24:32] != stamp or end < start):
        raise ValueError("invalid clock reply")
    received, sent = struct.unpack("!QQ", packet[32:48])
    if not 0 < received <= sent:
        raise ValueError("missing clock timestamp")
    if end - start > 1:
        raise SlowReply("slow clock reply")
    # Unfold timestamps into the NTP era nearest to the local clock.
    delta = (received + sent) / (2 * scale) - epoch - (start + end) / 2
    return delta - round(delta / scale) * scale
