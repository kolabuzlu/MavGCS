"""An ArduPlane that answers as ArduPlane does, without a network.

Not a test itself (run_all.py runs test_*.py only). It stands where the
connection stands, so the real MavlinkLink runs its real loop against it:
every frame the link sends is encoded and decoded by pymavlink, and every
answer comes back the same way.

What it copies was read in ArduPilot's own source (ArduPlane-stable, 4.7.3)
and checked against ArduPlane SITL, 2026-12-26:

- MISSION_CLEAR_ALL is refused while armed and flying the mission in AUTO.
  Anywhere else it is obeyed, and with the list goes the place in it
  (AP_Mission::clear). MISSION_COUNT keeps the place. Disarmed in AUTO it is
  obeyed too, and without a mission the aircraft goes to RTL by itself.
- A mission item with current=3 is Change Altitude, and draws a MISSION_ACK
  like the one that ends an upload.
- MISSION_REQUEST_LIST is answered with a MISSION_COUNT of that type. While
  an upload is going on, or has stopped half-way within the last eight
  seconds, that and MISSION_CLEAR_ALL are refused. (Only asked for here by
  `receiving`: the uploads of the other checks are not timed.)
- An item is given back in the frames that are not _INT, a landing with a 1
  in its last parameter, and item 0 of a mission is home.
- A waypoint is read once, as the aircraft sets out for it: on entering AUTO,
  on MISSION_SET_CURRENT, and on passing the one before (`set_out`). Where it
  flies to since then, and how high, is what POSITION_TARGET_GLOBAL_INT says,
  sent when asked for with MAV_CMD_REQUEST_MESSAGE; Change Altitude changes
  that height and nothing else.
- FENCE_TYPE is read into what is enforced only when FENCE_ENABLE changes
  (AC_Fence::update). MAV_CMD_DO_FENCE_ENABLE adds the types it names, or
  takes them away, and FENCE_ENABLE stays as it is.
- SYS_STATUS has a fence as present if it is in FENCE_TYPE, a polygon only
  with points; and as enabled if any is enforced and FENCE_ACTION is not 0.
"""

import collections
import os
import threading
import time

os.environ.setdefault("MAVLINK20", "1")

from pymavlink import mavutil

M = mavutil.mavlink
AUTO, LOITER = 10, 12
POLYGON = 4


class Plane:
    """The aircraft and the wire to it, in one: MavlinkLink's `master`."""

    def __init__(self, **params):
        self.params = dict({"FENCE_ENABLE": 0.0, "FENCE_TYPE": 4.0,
                            "FENCE_ACTION": 1.0, "BATT_CAPACITY": 5000.0,
                            "BATT_LOW_MAH": 1500.0, "TERRAIN_FOLLOW": 0.0},
                           **params)
        self.lose_reads = {}        # name -> how many reads go unanswered
        self.lose_writes = {}       # name -> how many writes never arrive
        self.lose_items = {}        # seq -> how many times it never arrives
        self.lose_next = {}         # message type -> the same, for the rest
        self.lose_said = {}         # the same for what it says itself
        self.goal = None            # (lat, lon, m AMSL) it is flying to
        self.goal_asked = 0         # how often it was asked for that
        self.mode = LOITER
        self.armed = True
        self.items = {0: [], 1: []}     # mission type -> the list held
        self.place = 0                  # the waypoint being flown to
        self.coming = None              # an upload: [type, count, items]
        self.stop_asking_at = None      # stall an upload at this item
        self.receiving = False          # refuse, as half-way in an upload
        self.one_list_only = False      # a firmware from before fence lists
        self.enforced = self._from_type() if self.params["FENCE_ENABLE"] else 0
        self.heard = []                 # what the link sent
        self.target_system = self.target_component = 0
        self.mav = M.MAVLink(self, srcSystem=255, srcComponent=190)
        self._ears = M.MAVLink(None)
        self._mouth = M.MAVLink(None, srcSystem=1, srcComponent=1)
        self._back = M.MAVLink(None)
        self._queue = collections.deque()
        self._ready = threading.Condition()
        self.say(self._heartbeat())

    def _from_type(self):
        return int(self.params["FENCE_TYPE"]) & ~8

    def _there(self):
        there = int(self.params["FENCE_TYPE"])
        return there if self.items[1] else there & ~POLYGON

    def status(self, times=2):
        """SYS_STATUS, as it comes every second."""
        bit = M.MAV_SYS_STATUS_GEOFENCE
        there = bit if self._there() else 0
        on = there if self.enforced and self.params["FENCE_ACTION"] else 0
        for _ in range(times):
            self.say(M.MAVLink_sys_status_message(
                there, on, there, 0, 12000, 100, 80, 0, 0, 0, 0, 0, 0))

    def _heartbeat(self):
        return M.MAVLink_heartbeat_message(
            M.MAV_TYPE_FIXED_WING, M.MAV_AUTOPILOT_ARDUPILOTMEGA,
            M.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED
            | (M.MAV_MODE_FLAG_SAFETY_ARMED if self.armed else 0),
            self.mode, M.MAV_STATE_ACTIVE, 3)

    # ---- the wire ------------------------------------------------------
    def say(self, msg):
        if self.lose_said.get(msg.get_type(), 0) > 0:
            self.lose_said[msg.get_type()] -= 1
            return
        for got in self._back.parse_buffer(msg.pack(self._mouth)) or []:
            with self._ready:
                self._queue.append(got)
                self._ready.notify()

    def write(self, data):
        for msg in self._ears.parse_buffer(bytes(data)) or []:
            self.heard.append(msg)
            self._obey(msg)

    def recv_match(self, type=None, blocking=False, timeout=None, **_k):
        end = time.time() + min(timeout or 0.0, 0.05)
        with self._ready:
            while True:
                while self._queue:
                    msg = self._queue.popleft()
                    if type is None or msg.get_type() == type:
                        return msg
                left = end - time.time()
                if left <= 0:
                    return None
                self._ready.wait(left)

    def close(self):
        pass

    # ---- the aircraft -----------------------------------------------------
    def set_out(self, seq):
        """On to this waypoint, as the mission has it now."""
        self.place = seq
        if 0 < seq < len(self.items[0]):
            item = self.items[0][seq]
            lat, lon, alt = (item[3:] if isinstance(item, tuple)
                             else (item.x / 1e7, item.y / 1e7, item.z))
            self.goal = (lat, lon, self.HOME[2] + alt)

    def say_goal(self):
        if self.goal is not None:
            self.say(M.MAVLink_position_target_global_int_message(
                1000, 0, 0xFFF8, int(round(self.goal[0] * 1e7)),
                int(round(self.goal[1] * 1e7)), self.goal[2],
                0, 0, 0, 0, 0, 0, 0, 0))

    def report(self, mode=None, armed=None):
        if mode is not None:
            if mode == AUTO and self.mode != AUTO:
                self.set_out(self.place or 1)
            self.mode = mode
        if armed is not None:
            self.armed = armed
        self.say(self._heartbeat())

    def _ask(self, seq):
        if self.stop_asking_at == seq:
            return
        self.say(M.MAVLink_mission_request_message(255, 190, seq,
                                                   self.coming[0]))

    def carry_on(self):
        """Let a stalled upload go on from where it stopped."""
        seq, self.stop_asking_at = self.stop_asking_at, None
        self._ask(seq)

    def _ack(self, result, kind):
        self.say(M.MAVLink_mission_ack_message(255, 190, result, kind))

    def _obey(self, msg):
        t = msg.get_type()
        if self.lose_next.get(t, 0) > 0:
            self.lose_next[t] -= 1
            return
        if t == "PARAM_SET" and self.lose_writes.get(msg.param_id, 0) > 0:
            self.lose_writes[msg.param_id] -= 1
            return
        if (t == "MISSION_ITEM_INT" and msg.current != 3
                and self.lose_items.get(msg.seq, 0) > 0):
            self.lose_items[msg.seq] -= 1
            return
        if t == "PARAM_REQUEST_READ":
            name = msg.param_id
            if self.lose_reads.get(name, 0) > 0:
                self.lose_reads[name] -= 1
            elif name in self.params:
                self._tell(name)
        elif t == "PARAM_SET":
            was = self.params.get(msg.param_id)
            self.params[msg.param_id] = msg.param_value
            if msg.param_id == "FENCE_ENABLE" and was != msg.param_value:
                self.enforced = self._from_type() if msg.param_value else 0
            self._tell(msg.param_id)
        elif t in ("MISSION_CLEAR_ALL", "MISSION_REQUEST_LIST") and (
                self.receiving):
            self._ack(M.MAV_MISSION_DENIED if t == "MISSION_REQUEST_LIST"
                      else M.MAV_MISSION_ERROR, msg.mission_type)
        elif t == "MISSION_REQUEST_LIST":
            kind = 0 if self.one_list_only else msg.mission_type
            self.say(M.MAVLink_mission_count_message(
                255, 190, len(self.items[kind]), kind))
        elif t == "MISSION_REQUEST_INT":
            self._give(msg.mission_type, msg.seq)
        elif t == "MISSION_CLEAR_ALL" and self.one_list_only:
            self.items[0] = []
            self._ack(M.MAV_MISSION_ACCEPTED, 0)
        elif t == "MISSION_CLEAR_ALL":
            self.coming = None
            if msg.mission_type == 0 and self.armed and self.mode == AUTO:
                self._ack(M.MAV_MISSION_ERROR, 0)
                return
            self.items[msg.mission_type] = []
            if msg.mission_type == 0:
                self.place = 0
                if self.mode == AUTO:
                    self.report(mode=11)        # RTL
            self._ack(M.MAV_MISSION_ACCEPTED, msg.mission_type)
        elif t == "MISSION_COUNT":
            self.coming = [msg.mission_type, msg.count, []]
            self._ask(0)
        elif t in ("MISSION_ITEM", "MISSION_ITEM_INT") and msg.current == 3:
            if self.goal is not None:
                self.goal = self.goal[:2] + (self.HOME[2] + msg.z,)
            self._ack(M.MAV_MISSION_ACCEPTED, 0)
        elif t == "MISSION_ITEM_INT" and self.coming is not None:
            kind, count, got = self.coming
            if msg.seq != len(got):
                return
            got.append(msg)
            if len(got) < count:
                self._ask(len(got))
            else:
                self.items[kind], self.coming = got, None
                self._ack(M.MAV_MISSION_ACCEPTED, kind)
        elif t == "MISSION_SET_CURRENT":
            if msg.seq < len(self.items[0]):
                self.set_out(msg.seq)
            self.say(M.MAVLink_mission_current_message(self.place))
        elif t == "COMMAND_LONG":
            result = M.MAV_RESULT_ACCEPTED
            if msg.command == M.MAV_CMD_DO_SET_MODE:
                self.report(mode=int(msg.param2))
            elif msg.command == M.MAV_CMD_DO_FENCE_ENABLE:
                named = int(msg.param2) or 15
                there = self._there()
                if not msg.param1:
                    self.enforced &= ~named
                elif there & named:
                    self.enforced |= there & named
                else:
                    result = M.MAV_RESULT_FAILED
            elif msg.command == M.MAV_CMD_REQUEST_MESSAGE:
                self.goal_asked += 1
                # As long as the fastest radio. Up to Python 3.12 the clock of
                # Windows goes in steps of 16 ms, and an answer in the same
                # one is not known to be one to this question.
                time.sleep(0.02)
                self.say_goal()
            self.say(M.MAVLink_command_ack_message(msg.command, result))

    HOME = (40.66, 30.105, 1116.09)

    def _give(self, kind, seq):
        """An item of the list held: as it was sent, or as a tuple (command,
        frame, (param1..4), lat, lon, alt)."""
        if seq >= len(self.items[kind]):
            self._ack(M.MAV_MISSION_INVALID_SEQUENCE, kind)
            return
        item = self.items[kind][seq]
        if kind == 0 and seq == 0:
            item = (16, 0, (0, 0, 0, 0)) + self.HOME
        elif not isinstance(item, tuple):
            item = (item.command, item.frame,
                    (item.param1, item.param2, item.param3, item.param4),
                    item.x / 1e7, item.y / 1e7, item.z)
        command, frame, params, lat, lon, alt = item
        if command == M.MAV_CMD_NAV_LAND and not params[3]:
            params = params[:3] + (1,)
        self.say(M.MAVLink_mission_item_int_message(
            255, 190, seq, {5: 0, 6: 3, 11: 10}.get(frame, frame), command, 0,
            1, *params, int(round(lat * 1e7)), int(round(lon * 1e7)), alt,
            kind))

    def _tell(self, name):
        self.say(M.MAVLink_param_value_message(
            name.encode(), self.params[name], M.MAV_PARAM_TYPE_REAL32, 1, 0))

    # ---- for the checks -----------------------------------------------------
    def sent(self, *types):
        return [m for m in self.heard if m.get_type() in types]
