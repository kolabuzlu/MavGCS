"""What the link says and asks for after something has gone wrong.

From the second round of the review of V2.5.4 (2026-12-26). The real
MavlinkLink against a scripted aircraft, over real sockets where the
sockets are the point. Each numbered part failed on V2.5.5:

1. A link that broke and came back by itself left RETURN HOME at "--" and
   the Terrain Follow button off: neither was asked for again.
2. Two links that both broke left CONNECTED up over nothing, and a second
   link added to recover from a break never put it back.
3. An aircraft that restarted streamed at its own rates, not at those
   chosen in Settings.
4. Connecting to an aircraft already flying wrote a parameter to it.
5. The turn arc was drawn from the gyro's rate, too wide in a bank.
6. Messages over 50 characters came out cut in two.
7. An elevon aircraft was said to have no elevator output.
8. A frame of a type pymavlink does not know was counted as one lost.
9. "UDP (connect to)" gave up at once if nobody was listening yet.
"""

import math
import os
import socket
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, Qt
from pymavlink import mavutil

import mavlink_link
import multilink
from fake_plane import FakePlane, TcpChannel, UdpChannel, free_port
from mavlink_link import MavlinkLink
from scripted_plane import M, Plane

app = QCoreApplication.instance() or QCoreApplication([])
fails = []
DIRECT = Qt.ConnectionType.DirectConnection
MavlinkLink.LINK_REOPEN_S = 0.3
real_open = mavlink_link._open_mavlink_connection


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


def wait_for(ready, seconds=8.0):
    end = time.time() + seconds
    while time.time() < end:
        if ready():
            return True
        time.sleep(0.02)
    return bool(ready())


PARAMS = {"BATT_CAPACITY": 5000.0, "BATT_LOW_MAH": 1500.0,
          "TERRAIN_FOLLOW": 1.0, "FENCE_ENABLE": 0.0, "FENCE_TYPE": 4.0,
          "FENCE_ACTION": 1.0}


class Port(TcpChannel):
    """A TCP port of an aircraft that answers for its parameters."""

    def __init__(self, port):
        super().__init__(port)
        self.reads = []

    def heard(self, data):
        for m in self.parser.parse_buffer(data) or []:
            self.got.append((m.get_type(), getattr(m, "command", None)))
            if m.get_type() == "PARAM_REQUEST_READ":
                self.reads.append(m.param_id)
                if m.param_id in PARAMS:
                    self.mav.send(M.MAVLink_param_value_message(
                        m.param_id.encode(), PARAMS[m.param_id],
                        M.MAV_PARAM_TYPE_REAL32, 1, 0))
                    self.send(self.out.buf)


def watched(link):
    link.told, link.limits, link.follow = [], [], []
    link.connection_status.connect(lambda c, _m: link.told.append(c), DIRECT)
    link.battery_limits_update.connect(
        lambda *a: link.limits.append(a), DIRECT)
    link.terrain_follow_update.connect(
        lambda on, _wait: link.follow.append(on), DIRECT)
    return link


print("")
print("1. one link that breaks and comes back by itself")
number = free_port(socket.SOCK_STREAM)
plane, port = FakePlane(), Port(number)
plane.channels.append(port)
plane.start()
link = watched(MavlinkLink("tcp:127.0.0.1:%d" % number))
link.start()
note("connects, and the settings are read",
     wait_for(lambda: link.limits and link.follow), link.told)
wait_for(lambda: False, 0.5)
link.limits.clear()
link.follow.clear()
port.hang_up()
note("broken: said at once", wait_for(lambda: link.told[-1] is False))
note("back: said too", wait_for(lambda: link.told[-1] is True), link.told)
note("and the battery's limits and Terrain Follow are asked for again",
     wait_for(lambda: link.limits and link.follow, 4.0),
     (link.limits, link.follow))

print("")
print("2. and several links")
# The only link goes for good; a second is added to get the aircraft back.
port.hang_up()
port.server.close()
wait_for(lambda: link.told[-1] is False)
other = free_port()
plane.channels.append(UdpChannel(other))
link.add_link("udpin:127.0.0.1:%d" % other)
note("a second one brings the aircraft back: said",
     wait_for(lambda: link.told[-1] is True), link.told)
plane.channels[1].close()
plane.channels[:] = []
link.stop()
plane.stop()

one, two = free_port(socket.SOCK_STREAM), free_port(socket.SOCK_STREAM)
plane = FakePlane()
plane.channels += [Port(one), Port(two)]
plane.start()
link = watched(MavlinkLink("tcp:127.0.0.1:%d" % one))
link.start()
wait_for(lambda: link.told and link.told[-1])
link.add_link("tcp:127.0.0.1:%d" % two)
wait_for(lambda: len(link._links) == 2
         and all(l.conn is not None and l.health.alive(time.time())
                 for l in link._links))
ports, plane.channels[:] = list(plane.channels), []
first = ports[0]
first.close()
wait_for(lambda: False, 1.0)
note("one of two broken: still connected", link.told[-1] is True, link.told)
ports[1].close()
note("both broken: said", wait_for(lambda: link.told[-1] is False, 5.0),
     link.told)
link.stop()
plane.stop()

print("")
print("3. an aircraft that restarts")
number = free_port()
plane = FakePlane()
plane.t0 -= 300.0                   # five minutes since it was powered up
port = UdpChannel(number)
plane.channels.append(port)
plane.start()
link = watched(MavlinkLink("udpin:127.0.0.1:%d" % number))
link.start()
wait_for(lambda: link.told and link.told[-1])
wait_for(lambda: False, 1.0)


def rate_requests():
    return len([1 for t, c in port.got if t == "REQUEST_DATA_STREAM"
                or c == M.MAV_CMD_SET_MESSAGE_INTERVAL])


asked = rate_requests()
wait_for(lambda: False, 1.0)
note("nothing is asked again while it runs",
     asked > 0 and rate_requests() == asked, "%d requests" % asked)
plane.t0 = time.time()
note("restarted: the rates are asked for again",
     wait_for(lambda: rate_requests() >= 2 * asked, 4.0),
     "%d requests" % rate_requests())
again = rate_requests()
wait_for(lambda: False, 1.0)
note("once", rate_requests() == again, "%d requests" % rate_requests())
link.stop()
plane.stop()

print("")
print("4. connecting to an aircraft")
SERVOS = {"GCS_PID_MASK": 0.0, "TRIM_THROTTLE": 45.0}
for n in range(1, 17):
    SERVOS["SERVO%d_FUNCTION" % n] = {1: 4.0, 2: 19.0, 3: 70.0}.get(n, 0.0)
for suffix, value in (("MIN", 1100.0), ("MAX", 1900.0), ("TRIM", 1500.0),
                      ("REVERSED", 0.0)):
    SERVOS["SERVO2_" + suffix] = value


def connected(plane, seconds, until=lambda _l: False, start=lambda _l: None):
    mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
    link = watched(MavlinkLink("scripted"))
    link.why, link.texts = [], []
    link.elevator_status.connect(link.why.append, DIRECT)
    link.status_text_update.connect(
        lambda t, _s: link.texts.append(t), DIRECT)
    start(link)
    link.start()
    wait_for(lambda: link.told and link.told[-1])
    end = time.time() + seconds
    while time.time() < end and not until(link):
        plane.report()
        time.sleep(0.1)
    return link


def want_balance(link):
    link._want_elevator = True


plane = Plane(**SERVOS)             # armed, as a Plane begins
link = connected(plane, 3.0, start=want_balance)
wrote = [m.param_id for m in plane.sent("PARAM_SET")]
note("in the air: nothing is written to it", wrote == [], wrote)
note("but it is asked, as before, which output is the elevator",
     link._elevator_ch == 2 and link._elevator_trim is not None
     and "TRIM_THROTTLE" in [m.param_id for m in
                             plane.sent("PARAM_REQUEST_READ")],
     link._elevator_ch)
plane.report(armed=False)
note("on the ground after that: as before, it is set up",
     wait_for(lambda: "GCS_PID_MASK" in [
         m.param_id for m in plane.sent("PARAM_SET")]),
     [m.param_id for m in plane.sent("PARAM_SET")])
link.stop()
plane = Plane(**dict(SERVOS, GCS_PID_MASK=2.0))
link = connected(plane, 3.0, start=want_balance)
note("in the air, set up on an earlier flight: nothing is missing",
     link._cg_setup_missing() == "" and not any(link.why)
     and not plane.sent("PARAM_SET"), link.why)
link.stop()

print("")
print("5. how fast it is turning")
for bank, pitch in ((0, 0), (37, 0), (60, 5), (-45, -10)):
    turn, r, p = math.radians(14.0), math.radians(bank), math.radians(pitch)
    seen = M.MAVLink_attitude_message(
        0, r, p, 0.0, -turn * math.sin(p),
        turn * math.cos(p) * math.sin(r), turn * math.cos(p) * math.cos(r))
    rate = getattr(MavlinkLink, "_heading_rate", lambda m: m.yawspeed)(seen)
    note("14 deg/s at %d degrees of bank" % bank,
         abs(math.degrees(rate) - 14.0) < 0.01, "%.1f" % math.degrees(rate))

print("")
print("6. what the aircraft says")
LONG = "PreArm: AHRS: EKF3 Yaw inconsistent 45 deg. Wait or reboot"
HUNDRED = "x" * 49 + " " + "y" * 50
plane = Plane()
link = connected(plane, 0.5)
link.texts.clear()


def say(text, number=0, skip=()):
    pieces = [text[i:i + 50] for i in range(0, len(text), 50)]
    for n, piece in enumerate(pieces):
        if n not in skip:
            plane.say(M.MAVLink_statustext_message(
                4, piece.encode(), number, n))


say("Flight plan received")
say(LONG, 7)
note("a short one at once, a long one whole",
     wait_for(lambda: len(link.texts) >= 2)
     and link.texts == ["Flight plan received", LONG], link.texts)
link.texts.clear()
say(HUNDRED, 8)
note("one that ends exactly at a piece's end, too",
     wait_for(lambda: link.texts == [HUNDRED], 4.0), link.texts)
link.texts.clear()
say(LONG, 9, skip=(1,))
wait_for(lambda: link.texts, 4.0)
note("the end lost: what there is of it", link.texts == [LONG[:50].strip()],
     link.texts)
link.texts.clear()
say(LONG, 10, skip=(0,))
wait_for(lambda: link.texts, 4.0)
note("the beginning lost: said to be", link.texts == ["..." + LONG[50:]],
     link.texts)
link.stop()

print("")
print("7. an aircraft without an elevator of its own")
for what, functions, words in (
        ("elevons", {1: 77.0, 2: 78.0}, "elevon mixing not supported"),
        ("neither", {1: 4.0}, "no elevator output found")):
    wing = dict(SERVOS)
    for n in range(1, 17):
        wing["SERVO%d_FUNCTION" % n] = functions.get(n, 0.0)
    plane = Plane(**wing)
    plane.armed = False
    plane._queue.clear()
    plane.say(plane._heartbeat())
    link = connected(plane, 4.0, start=want_balance)
    note("%s: said so" % what, link.why[-1:] == [words], link.why)
    plane.report(armed=True)
    time.sleep(0.2)
    plane.report(armed=False)
    time.sleep(0.4)
    note("and still, armed and disarmed since",
         link.why[-1:] == [words], link.why)
    link.stop()

print("")
print("8. a frame of a type nobody here knows")


def counted(frames, first=0):
    """What is counted as lost of these, as the link counts it."""
    ears, counter = M.MAVLink(None), multilink.SequenceCounter()
    ears.robust_parsing = True
    for raw in frames:
        for msg in ears.parse_buffer(raw) or []:
            if msg.get_type() == "BAD_DATA":
                continue
            if hasattr(multilink, "sender_and_sequence"):
                key, seq, checked = multilink.sender_and_sequence(msg)
                counter.count(key, seq, 0.0, checked)
            else:
                counter.count((msg.get_srcSystem(), msg.get_srcComponent()),
                              msg.get_seq(), 0.0)
    return counter


def frame(seq, unknown=False):
    mouth = M.MAVLink(None, srcSystem=1, srcComponent=1)
    mouth.seq = seq
    raw = bytearray(M.MAVLink_attitude_message(
        1, 0.1, 0, 1, 0, 0, 0).pack(mouth))
    if unknown:
        raw[7:10] = (54321).to_bytes(3, "little")
    return bytes(raw)


none = counted([frame(n) for n in range(40)])
every = counted([frame(n, unknown=n % 10 == 5) for n in range(40)])
gone = counted([frame(n, unknown=n % 10 == 5) for n in range(40) if n != 22])
lost = [k for k in vars(none) if "lost" in k or "miss" in k]
note("there is a figure to compare", bool(lost), lost)
note("is not one lost", all(getattr(every, k) == getattr(none, k)
                            for k in lost),
     [(k, getattr(every, k)) for k in lost])
note("and one really lost still is",
     any(getattr(gone, k) != getattr(none, k) for k in lost),
     [(k, getattr(gone, k)) for k in lost])

print("")
print("9. UDP to a program that is not listening yet")
mavlink_link._open_mavlink_connection = real_open
as_it_is = mavutil.mavudp.recv


def unheard(self, n=None):
    """macOS: nobody says that the heartbeat went to nobody."""
    try:
        return as_it_is(self, n)
    except ConnectionResetError:
        return ""


def answer(far, link):
    mouth = M.MAVLink(None, srcSystem=1, srcComponent=1)
    end = time.time() + 6
    while time.time() < end and True not in link.told:
        try:
            _data, who = far.recvfrom(2048)
        except OSError:
            continue
        far.sendto(M.MAVLink_heartbeat_message(
            M.MAV_TYPE_FIXED_WING, M.MAV_AUTOPILOT_ARDUPILOTMEGA,
            M.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED, 5, 4, 3).pack(mouth), who)


for what, recv in (("as this system has it", as_it_is),
                   ("not told that nobody listens", unheard)):
    mavutil.mavudp.recv = recv
    number = free_port()
    link = watched(MavlinkLink("udpout:127.0.0.1:%d" % number))
    link.start()
    wait_for(lambda: False, 1.5)
    note("%s: it is waited for" % what, link.isRunning(), link.told)
    far = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    far.bind(("127.0.0.1", number))
    far.settimeout(0.2)
    if link.isRunning():
        threading.Thread(target=answer, args=(far, link), daemon=True).start()
        wait_for(lambda: True in link.told, 6.0)
    note("and connected to when it is", True in link.told, link.told)
    link.stop()
    far.close()

print("")
if fails:
    print("%d FAILED:" % len(fails))
    for f in fails:
        print("  - " + f)
    sys.exit(1)
print("all passed")
