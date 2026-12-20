# FILE: alerts.py - decides which detected objects deserve a spoken warning, how urgent it is, and its
# wording.
"""Automatic spoken warnings: which objects are worth mentioning, and in what words."""
# Allow newer type hints on all supported Python versions.
from __future__ import annotations

# deque: a list that is fast to remove from at the front.
from collections import deque
# For building simple data classes.
from dataclasses import dataclass

# The app's settings.
from .config import Config
# The distance ranking (close/near/far) and the tracked object class.
from .world import RANGE_RANK, TrackedObject

# Lower number = more urgent. A more urgent message interrupts a less urgent one.
P_STATUS = 0.0      # "Camera lost."
P_URGENT = 1.0      # in the path and close, or approaching in the path
P_RESPONSE = 1.5    # answer to something the user asked
P_IMPORTANT = 2.0   # approaching from the side, or ahead and near; known person arriving
P_INFO = 3.0        # everything else: only spoken on request


# Automatic constructor for the class below.
@dataclass
# One warning that is ready to be spoken.
class Alert:
    # The sentence to say.
    text: str
    # Its urgency (lower = more urgent).
    priority: float
    pan: str | None             # left | ahead | right, for stereo panning
    # The Frigate ID of the object it's about.
    object_id: str | None = None
    # Whether the object was approaching.
    approaching: bool = False


# The word to say for an object: a person's name if known, otherwise its type.
def spoken_name(obj: TrackedObject, cfg: Config) -> str:
    # Get the recognized person's name, if any.
    name = obj.name(cfg.faces.min_score)
    # If we know who it is...
    if name:
        # ...say the name.
        return name
    # Look the object type up in the table.
    info = cfg.objects.get(obj.label)
    # Say its friendly name, or Frigate's own label if it isn't in the table.
    return info.name if info else obj.label


# Build the sentence that describes an object.
def describe(obj: TrackedObject, cfg: Config, approaching: bool = False) -> str:
    """'Jordan approaching, ahead, near.' / 'Chair, left, close.'"""
    # What or who it is.
    who = spoken_name(obj, cfg)
    # Make the first letter a capital.
    who = who[:1].upper() + who[1:]
    # Look up the object type.
    info = cfg.objects.get(obj.label)
    # Is it something that can move by itself?
    moving = info is not None and info.kind == "moving"
    # Start the sentence, adding "approaching" only for things that move.
    parts = [who + (" approaching" if approaching and moving else "")]
    # If the direction is known...
    if obj.direction:
        # ...add it.
        parts.append(obj.direction)
    # If the distance is known...
    if obj.range:
        # ...add it.
        parts.append(obj.range)
    # Join the pieces with commas and finish with a full stop.
    return ", ".join(parts) + "."


# The rules for when to warn.
class AlertPolicy:
    # Set up the rules.
    def __init__(self, cfg: Config):
        # Keep the settings.
        self.cfg = cfg
        # Times of recent warnings, for the per-minute limit.
        self._spoken_times: deque[float] = deque()
        # When each person's arrival was last announced.
        self._arrivals: dict[str, float] = {}

    # Decide how urgent an object is.
    def priority(self, obj: TrackedObject, now: float) -> float | None:
        """P_URGENT, P_IMPORTANT, P_INFO, or None if it's not something we talk about."""
        # Short name for the warning settings.
        a = self.cfg.alerts
        # Unknown type, or Frigate isn't sure enough...
        if obj.label not in self.cfg.objects or obj.score < a.min_score:
            # ...so ignore it.
            return None
        # We don't know where it is...
        if obj.direction is None or obj.range is None:
            # ...so nothing useful can be said.
            return None
        # Small household items...
        if self.cfg.objects[obj.label].kind == "item":
            return P_INFO  # cups, phones, laptops: described on request, never a warning
        # Is it getting closer?
        approaching = obj.approaching(now, a.approach_window_s, a.approach_growth)
        # Is it straight ahead and within a few steps?
        in_path = obj.direction == "ahead" and obj.range in ("close", "near")
        # In the path, and either very close or coming closer...
        if in_path and (obj.range == "close" or approaching):
            # ...is the most urgent case.
            return P_URGENT
        # Approaching from elsewhere, or ahead at medium distance...
        if approaching or (obj.direction == "ahead" and obj.range == "near"):
            # ...is important.
            return P_IMPORTANT
        # Anything else is only mentioned when asked.
        return P_INFO

    # Decide whether to speak a warning now. Called for each object update.
    def evaluate(self, obj: TrackedObject, now: float, check_age: bool = True) -> Alert | None:
        """Should this object update be spoken now?

        check_age=False rechecks an object from what is known now, not from a new camera frame.
        """
        # Short name for the warning settings.
        a = self.cfg.alerts
        # Warnings are switched off in the settings...
        if not a.enabled:
            # ...so stay silent.
            return None
        # How urgent is it?
        p = self.priority(obj, now)
        # Not important enough...
        if p is None or p > P_IMPORTANT:
            # ...so stay silent.
            return None
        # The camera frame is too old...
        if check_age and a.max_age_s and now - obj.frame_time > a.max_age_s:
            return None  # describes a scene that has already changed
        # Is it getting closer?
        approaching = obj.approaching(now, a.approach_window_s, a.approach_growth)
        # We warned about this same object a moment ago...
        if obj.announced_at and now - obj.announced_at < a.cooldown_s:
            # Has it started approaching since then?
            escalated = approaching and not obj.announced_approaching
            # Has it moved to a different side?
            moved = obj.direction != obj.announced_direction
            # If neither has changed...
            if not (escalated or moved):
                # ...don't repeat ourselves.
                return None
        # While the oldest recorded warning is over a minute old...
        while self._spoken_times and now - self._spoken_times[0] > 60:
            # ...forget it.
            self._spoken_times.popleft()
        # Not urgent, and the per-minute limit is reached...
        if p > P_URGENT and len(self._spoken_times) >= a.max_per_minute:
            return None  # busy scene: only urgent warnings
        # Create the warning to be spoken.
        return Alert(describe(obj, self.cfg, approaching), p, obj.direction, obj.id, approaching)

    # Remember that a warning was spoken.
    def mark_spoken(self, alert: Alert, obj: TrackedObject | None, now: float) -> None:
        # Count it toward the per-minute limit.
        self._spoken_times.append(now)
        # If it was about an object...
        if obj is not None:
            # ...note when it was announced...
            obj.announced_at = now
            # ...on which side...
            obj.announced_direction = obj.direction
            # ...and whether it was approaching.
            obj.announced_approaching = alert.approaching

    # Decide whether to announce a known person arriving.
    def arrival(self, obj: TrackedObject, now: float) -> Alert | None:
        """'Jordan is here, left.' the first time a known person is recognized."""
        # Short name for the face settings.
        f = self.cfg.faces
        # Switched off, or already announced...
        if not f.announce_arrivals or obj.arrival_announced:
            # ...so do nothing.
            return None
        # Who is it?
        name = obj.name(f.min_score)
        # Not recognized yet...
        if not name:
            # ...so wait.
            return None
        # Mark as announced so it happens once per sighting.
        obj.arrival_announced = True
        # When did we last announce this person?
        last = self._arrivals.get(name)
        # Very recently...
        if last is not None and now - last < f.arrival_cooldown_s:
            # ...so don't repeat it.
            return None
        # Remember this announcement's time.
        self._arrivals[name] = now
        # Add the direction if it's known.
        where = f", {obj.direction}" if obj.direction else ""
        # Create the announcement.
        return Alert(f"{name} is here{where}.", P_IMPORTANT, obj.direction, obj.id)


# Gives objects an order, so that answers mention the most important first.
def sort_key(obj: TrackedObject, policy: AlertPolicy, now: float):
    """Most urgent first, then closest."""
    # The object's urgency.
    p = policy.priority(obj, now)
    # Sort by urgency, then range, then metres (large numbers stand in for unknown).
    return (p if p is not None else 9, RANGE_RANK.get(obj.range or "far", 3), obj.distance_m or 99)
