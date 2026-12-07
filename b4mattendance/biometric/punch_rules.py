"""Deciding whether a punch is an arrival or a departure.

Pure Python: no Frappe, no database, no device. A punch goes in, a direction
comes out, so the rules can be reasoned about and tested on their own.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

# What a ZKTeco machine puts in the "punch" (state) field. Machines with the
# punch-state key enabled report one of these; others report 255 (no opinion).
ZK_ARRIVAL_CODES = frozenset({0, 4})  # check-in, overtime-in
ZK_DEPARTURE_CODES = frozenset({1, 5})  # check-out, overtime-out

ARRIVAL = "IN"
DEPARTURE = "OUT"
UNMARKED = ""  # store the check-in, let the Shift Type decide
REPEAT = "REPEAT"  # the same finger twice within the repeat window: do not store

# Values of Biometric Device.punch_direction
FOLLOW_SOURCE = "AUTO"
ALWAYS_ARRIVAL = "IN"
ALWAYS_DEPARTURE = "OUT"
NEVER_MARK = "None"

BREAK_TYPES = frozenset({"BREAK_START", "BREAK_END"})


def zk_state_to_type(state) -> str:
	"""Map a ZK punch state code to IN / OUT / '' (unknown)."""
	try:
		state = int(state)
	except TypeError, ValueError:
		return ""
	if state in ZK_ARRIVAL_CODES:
		return ARRIVAL
	if state in ZK_DEPARTURE_CODES:
		return DEPARTURE
	return ""


@dataclass(frozen=True)
class Reading:
	"""The last check-in already known for a person."""

	at: datetime
	direction: str


class DirectionRule:
	"""Turns a punch into IN, OUT, unmarked, or REPEAT.

	Precedence: a device forced to IN/OUT/None wins; then whatever the source
	itself reported (device state code or central app punch type); otherwise
	arrivals and departures alternate from the person's previous check-in.

	Two guards keep the inference honest: a press repeated within
	`repeat_window` is one event, and an arrival older than `open_shift_limit`
	was never closed, so the next punch starts a new day instead of closing a
	shift that ran all night.
	"""

	def __init__(self, mode=FOLLOW_SOURCE, repeat_window_minutes=2, open_shift_limit_hours=14):
		self.mode = mode or FOLLOW_SOURCE
		self.repeat_window = timedelta(minutes=repeat_window_minutes or 0)
		self.open_shift_limit = timedelta(hours=open_shift_limit_hours or 14)

	def decide(self, at: datetime, reported: str, previous: Reading | None) -> str:
		if self.mode == ALWAYS_ARRIVAL:
			return ARRIVAL
		if self.mode == ALWAYS_DEPARTURE:
			return DEPARTURE
		if self.mode == NEVER_MARK:
			return UNMARKED

		if (
			previous is not None
			and abs(at - previous.at) <= self.repeat_window
			and (not reported or reported == previous.direction)
		):
			return REPEAT

		if reported in (ARRIVAL, DEPARTURE):
			return reported

		if previous is None:
			return ARRIVAL
		if previous.direction != ARRIVAL:
			return ARRIVAL
		if at - previous.at > self.open_shift_limit:
			return ARRIVAL
		return DEPARTURE


def break_to_log_type(punch_type: str) -> str:
	"""When breaks are recorded, a break start leaves and a break end returns."""
	return {"BREAK_START": DEPARTURE, "BREAK_END": ARRIVAL}.get(punch_type, "")
