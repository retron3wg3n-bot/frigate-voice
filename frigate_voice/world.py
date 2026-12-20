# FILE: world.py - the app's memory of what the camera sees right now.
# Warnings (alerts.py) and answers (responder.py) are both based on the objects stored here.
"""What the camera currently sees: one TrackedObject per Frigate tracked object.

Fed by two MQTT topics:
  frigate/events                - objects appearing, changing zone, leaving
  frigate/tracked_object_update - face recognition attempts (type "face")

Frigate does not publish every frame. It publishes when an object appears, gets a better
snapshot, changes zone, or ends. Direction and range therefore come mainly from zones
(see README: a 3x3 grid such as "left_close"), with the box as a fallback.

A stationary object (a chair, a bed) sends nothing new for as long as it stays put, so after
the app starts, or after the camera comes back, it would be missing. seed() fills those in
from Frigate's HTTP API (objects whose tracking is still in progress).
"""
# Allow newer type hints on all supported Python versions.
from __future__ import annotations

# Trigonometry, for estimating distance.
import math
# Locks, because several threads use this memory at once.
import threading
# The current time.
import time
# deque: a list that drops its oldest entries automatically.
from collections import deque
# For building simple data classes.
from dataclasses import dataclass, field

# The distance words and the app's settings.
from .config import RANGES, Config

# Number each distance so they can be compared (smaller = nearer).
RANGE_RANK = {r: i for i, r in enumerate(RANGES)}  # close=0, near=1, far=2
# Swaps left and right for a camera that faces the user.
MIRRORED = {"left": "right", "right": "left"}


# Automatic constructor for the class below.
@dataclass
# Everything known about one object in view.
class TrackedObject:
    # Frigate's unique ID for it.
    id: str
    # What it is, e.g. "person" or "chair".
    label: str
    # Which camera sees it.
    camera: str
    # When the app first heard of it.
    first_seen: float
    # When the app last heard of it.
    last_update: float
    # When the camera frame was taken.
    frame_time: float
    # How sure Frigate is of what it is (0 to 1).
    score: float = 0.0
    # The rectangle around it in the picture.
    box: tuple[float, float, float, float] | None = None  # normalized x1, y1, x2, y2
    # The Frigate zones it is in.
    zones: list[str] = field(default_factory=list)
    # Whether it is standing still.
    stationary: bool = False
    sub_label: str | None = None        # set by Frigate once a face is confidently recognized
    # How sure Frigate is of that name.
    sub_label_score: float = 0.0
    face_name: str | None = None        # latest face recognition attempt
    # How sure that attempt was.
    face_score: float = 0.0
    # left, ahead or right.
    direction: str | None = None
    # close, near or far.
    range: str | None = None
    # Estimated distance in metres.
    distance_m: float | None = None
    range_history: deque = field(default_factory=lambda: deque(maxlen=20))   # (time, rank)
    height_history: deque = field(default_factory=lambda: deque(maxlen=20))  # (time, box height)
    # bookkeeping for alerts
    # When it was last spoken about.
    announced_at: float = 0.0
    # Which side it was on then.
    announced_direction: str | None = None
    # Whether it was approaching then.
    announced_approaching: bool = False
    # Whether this person's arrival has been announced.
    arrival_announced: bool = False

    # Get the person's name.
    def name(self, face_min_score: float) -> str | None:
        """The person's name if known with enough confidence."""
        # Frigate has confirmed the name...
        if self.sub_label:
            # ...so use it.
            return self.sub_label
        # Otherwise, if a recognition attempt was confident enough...
        if self.face_name and self.face_score >= face_min_score:
            # ...use that name.
            return self.face_name
        # Unknown person, or not a person.
        return None

    # Work out whether the object is coming closer.
    def approaching(self, now: float, window_s: float, growth: float) -> bool:
        """Getting closer: its range got nearer, or its box grew, within the window."""
        # First test: the close/near/far distance.
        if self.range is not None:
            # Its distance ranking now.
            current = RANGE_RANK[self.range]
            # Was it farther away within the last few seconds?
            if any(now - t <= window_s and rank > current for t, rank in self.range_history):
                # Then it's approaching.
                return True
        # Second test: its size in the picture.
        if self.box is not None:
            # How tall its box is now.
            h_now = self.box[3] - self.box[1]
            # Compare with each recent height.
            for t, h in self.height_history:
                # If it has grown enough within the time window...
                if now - t <= window_s and h > 0 and h_now / h >= growth:
                    # ...it's approaching.
                    return True
        # Otherwise it isn't.
        return False


# Decide left, ahead or right from the position in the picture.
def direction_from_box(box, left_edge: float, right_edge: float) -> str:
    # Find the box's horizontal centre (0 = left edge, 1 = right edge).
    cx = (box[0] + box[2]) / 2
    # In the left part...
    if cx < left_edge:
        # ...so it's on the left.
        return "left"
    # In the right part...
    if cx > right_edge:
        # ...so it's on the right.
        return "right"
    # Otherwise it's ahead.
    return "ahead"


# Estimate distance: things look smaller when farther away.
def distance_from_box(box, height_m: float | None, vfov_deg: float) -> float | None:
    """Rough distance from apparent height. None if unknown or the box is cut off."""
    # The object's real height isn't known...
    if not height_m:
        # ...so it can't be estimated.
        return None
    # The box's height as a fraction of the picture.
    h = box[3] - box[1]
    # Box is tiny, or touches the top or bottom edge (partly out of view)...
    if h <= 0.01 or box[1] <= 0.01 or box[3] >= 0.99:
        # ...so an estimate would be wrong.
        return None
    # The camera's focal length, from its viewing angle.
    focal = 0.5 / math.tan(math.radians(vfov_deg) / 2)
    # Distance = real height x focal length / apparent height.
    return height_m * focal / h


# Turn metres into close, near or far.
def range_from_distance(d: float | None, close_m: float, near_m: float) -> str | None:
    # Distance not known...
    if d is None:
        # ...so neither is the range.
        return None
    # Within the "close" limit.
    if d < close_m:
        # Very near.
        return "close"
    # Within the "near" limit.
    if d < near_m:
        # Medium distance.
        return "near"
    # Everything else is far.
    return "far"


# Read a person's name out of a Frigate message.
def _parse_sub_label(value) -> tuple[str | None, float]:
    """Frigate sends null, "Name", or ["Name", score]."""
    # Nothing there...
    if not value:
        # ...so no name.
        return None, 0.0
    # It's a list of name and score.
    if isinstance(value, (list, tuple)):
        # The first item is the name.
        name = value[0] if value else None
        # The second, if present, is the score.
        score = float(value[1]) if len(value) > 1 and value[1] is not None else 0.0
    # It's just a name.
    else:
        # Use the name, with no score.
        name, score = str(value), 0.0
    # If Frigate doesn't actually know who it is...
    if not name or str(name).lower() == "unknown":
        # ...return no name.
        return None, 0.0
    # Return the name and score.
    return str(name), score


# Automatic constructor for the class below.
@dataclass
# Where and when a known person was last seen.
class SeenName:
    # When.
    time: float
    # Which side they were on.
    direction: str | None
    # How far away they were.
    range: str | None


# Keeps track of all the objects in view.
class WorldModel:
    # Start with nothing in view.
    def __init__(self, cfg: Config):
        # Keep the settings.
        self.cfg = cfg
        # A lock so that only one thread changes the memory at a time.
        self._lock = threading.RLock()
        # The objects in view, stored by Frigate ID.
        self._objects: dict[str, TrackedObject] = {}
        self.last_seen: dict[str, SeenName] = {}   # name -> where and when last seen

    # ------------------------------------------------------------------ updates

    # Update the memory from a Frigate object message.
    def apply_event(self, payload: dict, now: float | None = None) -> TrackedObject | None:
        """Apply a frigate/events message. Returns the updated object, or None."""
        # Use the current time unless one was given (tests give one).
        now = time.time() if now is None else now
        # Frigate sends "before" and "after" states; we want "after".
        after = payload.get("after") or {}
        # The object's ID.
        obj_id = after.get("id")
        # A message without an ID...
        if not obj_id:
            # ...can't be used.
            return None
        # The object is on a different camera...
        if self.cfg.frigate.camera and after.get("camera") not in (None, self.cfg.frigate.camera):
            # ...so ignore it.
            return None
        # Lock the memory while changing it.
        with self._lock:
            # The object has left the view.
            if payload.get("type") == "end" or after.get("end_time"):
                # Remove it.
                obj = self._objects.pop(obj_id, None)
                # If we knew about it...
                if obj is not None:
                    # ...remember where the person was last seen.
                    self._remember(obj, now)
                # It's no longer an object in view.
                return None
            # Frigate decided it was a mistake...
            if after.get("false_positive"):
                # ...so ignore it.
                return None
            # Do we already know this object?
            obj = self._objects.get(obj_id)
            # If not...
            if obj is None:
                # ...create a record for it.
                obj = TrackedObject(
                    # Its ID.
                    id=obj_id,
                    # Its type, with underscores turned into spaces.
                    label=str(after.get("label", "object")).replace("_", " "),
                    # Its camera.
                    camera=str(after.get("camera", "")),
                    # First seen now.
                    first_seen=now,
                    # Updated now.
                    last_update=now,
                    # The camera frame's time, or now if missing.
                    frame_time=float(after.get("frame_time") or now),
                )
                # Add it to the memory.
                self._objects[obj_id] = obj
            # Note that we've just heard about it.
            obj.last_update = now
            # Update the camera frame's time.
            obj.frame_time = float(after.get("frame_time") or now)
            # Update how sure Frigate is, keeping the old value if none was sent.
            obj.score = float(after.get("score") or after.get("top_score") or obj.score)
            # Update whether it's standing still.
            obj.stationary = bool(after.get("stationary", False))
            # Update which zones it's in.
            obj.zones = list(after.get("current_zones") or [])
            # Get its rectangle in the picture.
            box = after.get("box")
            # If there's a proper rectangle (4 numbers)...
            if box and len(box) == 4:
                # ...get the picture size...
                w, h = self.cfg.frigate.detect_width, self.cfg.frigate.detect_height
                # ...and convert the pixels to fractions from 0 to 1.
                obj.box = (
                    # Left edge.
                    min(max(box[0] / w, 0.0), 1.0),
                    # Top edge.
                    min(max(box[1] / h, 0.0), 1.0),
                    # Right edge.
                    min(max(box[2] / w, 0.0), 1.0),
                    # Bottom edge.
                    min(max(box[3] / h, 0.0), 1.0),
                )
                # Record its height, to notice when it's growing (approaching).
                obj.height_history.append((now, obj.box[3] - obj.box[1]))
            # Read the person's name, if Frigate sent one.
            name, score = _parse_sub_label(after.get("sub_label"))
            # If there is a name...
            if name:
                # ...save it and its score.
                obj.sub_label, obj.sub_label_score = name, score
            # Work out its direction and distance.
            self._locate(obj, now)
            # Return the updated object.
            return obj

    # Update the memory from a face recognition message.
    def apply_face(self, payload: dict, now: float | None = None) -> TrackedObject | None:
        """Apply a frigate/tracked_object_update message of type "face"."""
        # Use the current time unless one was given.
        now = time.time() if now is None else now
        # Not a face message...
        if payload.get("type") != "face":
            # ...so ignore it.
            return None
        # Lock the memory while changing it.
        with self._lock:
            # Find the person it's about.
            obj = self._objects.get(payload.get("id", ""))
            # If we aren't tracking them...
            if obj is None:
                # ...ignore it.
                return None
            # The recognized name.
            name = payload.get("name")
            # If it's a real name...
            if name and str(name).lower() != "unknown":
                # ...save it...
                obj.face_name = str(name)
                # ...along with how sure Frigate is.
                obj.face_score = float(payload.get("score") or 0.0)
            # Note that we've just heard about them.
            obj.last_update = now
            # Is the name certain enough to use?
            known = obj.name(self.cfg.faces.min_score)
            # If so...
            if known:
                # ...record where and when they were seen.
                self.last_seen[known] = SeenName(now, obj.direction, obj.range)
            # Return the updated person.
            return obj

    # Forget every object (when the camera or Frigate goes offline).
    def clear(self) -> None:
        # Lock the memory.
        with self._lock:
            # Empty it.
            self._objects.clear()

    # Fill the memory with objects that were already in view.
    def seed(self, events: list[dict], now: float | None = None) -> int:
        """Add objects Frigate is already tracking, from GET /api/events?in_progress=1.

        Each event has: id, camera, label, sub_label, zones (every zone it has entered),
        start_time, and data.box = [x, y, width, height] as fractions of the frame.
        Objects already known from MQTT are left alone. Seeded objects carry their start time
        as frame_time, so they are never spoken as fresh warnings; they are there to be
        described and found. Returns how many were added.
        """
        # Use the current time unless one was given.
        now = time.time() if now is None else now
        # Counts how many are added.
        added = 0
        # Lock the memory while changing it.
        with self._lock:
            # Go through each object Frigate reported.
            for ev in events or []:
                # Its ID.
                obj_id = ev.get("id")
                # No ID, already known, or already finished...
                if not obj_id or obj_id in self._objects or ev.get("end_time"):
                    # ...so skip it.
                    continue
                # On a different camera...
                if self.cfg.frigate.camera and ev.get("camera") not in (None, self.cfg.frigate.camera):
                    # ...so skip it.
                    continue
                # Its type.
                label = str(ev.get("label", "object")).replace("_", " ")
                # Its extra details.
                data = ev.get("data") or {}
                # Look up the type in our table.
                info = self.cfg.objects.get(label)
                # Is it something that moves?
                moving = info is not None and info.kind == "moving"
                # Create a record for it.
                obj = TrackedObject(
                    id=obj_id, label=label, camera=str(ev.get("camera", "")),
                    first_seen=now, last_update=now,
                    frame_time=float(ev.get("start_time") or 0.0),
                    score=float(data.get("score") or data.get("top_score") or ev.get("top_score") or 0.0),
                    # Not moving now (or it would be sending updates); keep it until it ends.
                    stationary=not moving,
                )
                # Its rectangle, from either place Frigate may put it.
                box = data.get("box") or ev.get("box")
                # If there's a proper rectangle...
                if box and len(box) == 4:
                    if max(box) <= 1.0:      # Frigate 0.14+: [x, y, w, h] as fractions
                        # Read left, top, width and height.
                        x, y, w, h = (float(v) for v in box)
                        # Convert to left, top, right, bottom.
                        obj.box = (x, y, min(x + w, 1.0), min(y + h, 1.0))
                    else:                    # older: pixels [x1, y1, x2, y2] at the detect size
                        # The size of the detection picture.
                        fw, fh = self.cfg.frigate.detect_width, self.cfg.frigate.detect_height
                        # Convert the pixels to fractions.
                        obj.box = (box[0] / fw, box[1] / fh, box[2] / fw, box[3] / fh)
                # "zones" is every zone the object has entered, not where it is now. That is the
                # same thing for furniture; for a person who has walked around it is not, so
                # people are placed by their box.
                # Use the zones for furniture only.
                obj.zones = [] if moving else list(ev.get("zones") or [])
                # Read the person's name, if any.
                name, score = _parse_sub_label(ev.get("sub_label"))
                # If there is one...
                if name:
                    # ...save it.
                    obj.sub_label, obj.sub_label_score = name, score
                # Add the object to the memory.
                self._objects[obj_id] = obj
                # Work out its direction and distance.
                self._locate(obj, now)
                # Count it.
                added += 1
        # Return how many were added.
        return added

    # ------------------------------------------------------------------ queries

    # List what is in view now.
    def visible(self, now: float | None = None) -> list[TrackedObject]:
        """Objects currently in view (drops moving objects with no news for stale_s)."""
        # Use the current time unless one was given.
        now = time.time() if now is None else now
        # Lock the memory.
        with self._lock:
            # Check each object (using a copy of the list, as some may be removed).
            for obj_id, obj in list(self._objects.items()):
                # It can move, and we've heard nothing for too long...
                if not obj.stationary and now - obj.last_update > self.cfg.frigate.stale_s:
                    # ...so remember where the person was...
                    self._remember(obj, now)
                    # ...and remove it.
                    del self._objects[obj_id]
            # Return what's left.
            return list(self._objects.values())

    # Look up one object by its ID.
    def get(self, obj_id: str) -> TrackedObject | None:
        # Lock the memory.
        with self._lock:
            # Return it, or None if it isn't there.
            return self._objects.get(obj_id)

    # Find the recognized people in view.
    def known_names_visible(self, now: float | None = None) -> dict[str, TrackedObject]:
        # Start with an empty result.
        out = {}
        # Check each object.
        for obj in self.visible(now):
            # Does it have a known name?
            name = obj.name(self.cfg.faces.min_score)
            # If so...
            if name:
                # ...add it.
                out[name] = obj
        # Return name -> object.
        return out

    # ------------------------------------------------------------------ helpers

    # Work out an object's direction and distance.
    def _locate(self, obj: TrackedObject, now: float) -> None:
        # Short name for the settings.
        a = self.cfg.alerts
        # Neither is known yet.
        direction = rng = None
        # 1. Zones: pick the closest configured zone the object is in.
        # No matching zone yet.
        best = None
        # Check each zone it's in.
        for z in obj.zones:
            # If the app knows the zone...
            if z in self.cfg.zones:
                # ...get its direction and distance.
                d, r = self.cfg.zones[z]
                # If it's the nearest so far...
                if best is None or RANGE_RANK[r] < RANGE_RANK[best[1]]:
                    # ...keep it.
                    best = (d, r)
        # If a zone matched...
        if best:
            # ...use it.
            direction, rng = best
        # 2. Box fallback.
        # Clear the old estimate.
        obj.distance_m = None
        # If we have its rectangle...
        if obj.box is not None:
            # ...and no zone gave a direction...
            if direction is None:
                # ...use its position in the picture.
                direction = direction_from_box(obj.box, a.left_edge, a.right_edge)
            # Look up its type.
            info = self.cfg.objects.get(obj.label)
            # Estimate the distance in metres from its apparent size.
            obj.distance_m = distance_from_box(
                obj.box, info.height_m if info else None, self.cfg.frigate.vertical_fov_deg
            )
            # If no zone gave a distance...
            if rng is None:
                # ...use the estimate.
                rng = range_from_distance(obj.distance_m, a.close_m, a.near_m)
        # If the camera faces the user...
        if self.cfg.frigate.mirror and direction in MIRRORED:
            direction = MIRRORED[direction]   # camera faces the user: its left is their right
        # If the distance changed...
        if rng is not None and (not obj.range_history or obj.range_history[-1][1] != RANGE_RANK[rng]):
            # ...add it to the history, to notice approaching.
            obj.range_history.append((now, RANGE_RANK[rng]))
        # Save the results.
        obj.direction, obj.range = direction, rng
        # Is it a known person?
        name = obj.name(self.cfg.faces.min_score)
        # If so...
        if name:
            # ...record where and when they were seen.
            self.last_seen[name] = SeenName(now, direction, rng)

    # Save where a known person was when they left.
    def _remember(self, obj: TrackedObject, now: float) -> None:
        # Is it a known person?
        name = obj.name(self.cfg.faces.min_score)
        # If so...
        if name:
            # ...record it, so "where is Jordan" can say when they were last seen.
            self.last_seen[name] = SeenName(now, obj.direction, obj.range)
