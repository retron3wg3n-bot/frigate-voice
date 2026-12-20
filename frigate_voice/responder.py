# FILE: responder.py - writes the spoken answer to each voice command.
# It takes an Intent from intents.py, looks in the world memory (world.py) and returns a sentence.
"""Answers voice commands from what Frigate currently detects, tracks and recognizes."""
# Allow newer type hints on all supported Python versions.
from __future__ import annotations

# The current time.
import time
# For building simple data classes.
from dataclasses import dataclass, field
# Type hint for "a function".
from typing import Callable

# Wording and sorting shared with the warnings.
from .alerts import AlertPolicy, describe, sort_key, spoken_name
# The app's settings.
from .config import Config
# The help text and the Intent class.
from .intents import HELP_TEXT, Intent
# The objects in view.
from .world import RANGE_RANK, TrackedObject, WorldModel

# How each direction begins a sentence.
SIDE_HEADINGS = {"ahead": "Ahead", "left": "On your left", "right": "On your right"}
# What to say when a direction is empty.
SIDE_NOTHING = {"ahead": "Nothing ahead.", "left": "Nothing on your left.", "right": "Nothing on your right."}

# Numbers as words, which sound more natural.
NUMBER_WORDS = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]


# Turn a number into a word.
def number(n: int) -> str:
    # Use the word from 0 to 10, digits otherwise.
    return NUMBER_WORDS[n] if 0 <= n < len(NUMBER_WORDS) else str(n)


# Make a word plural if needed.
def plural(word: str, n: int) -> str:
    # Just one...
    if n == 1:
        # ...so leave it alone.
        return word
    # A special case:
    if word == "person":
        # person -> people.
        return "people"
    # Words such as bench or couch...
    if word.endswith(("s", "ch", "sh")):
        # ...add "es".
        return word + "es"
    # All others add "s".
    return word + "s"


# Turn seconds into words such as "2 minutes ago".
def ago(seconds: float) -> str:
    # Round down to whole seconds.
    s = int(seconds)
    # Under a minute:
    if s < 60:
        # "just now", or the number of seconds.
        return "just now" if s < 10 else f"{s} seconds ago"
    # Whole minutes.
    m = s // 60
    # Give the minutes, or "over an hour ago".
    return "a minute ago" if m == 1 else (f"{m} minutes ago" if m < 60 else "over an hour ago")


# Questions about what's in view. Their answers mean nothing while the camera can't be used.
SCENE_INTENTS = {"whats_ahead", "who", "find_object", "count", "describe_scene", "describe_side",
                 "path_clear"}


# Automatic constructor for the class below.
@dataclass
# The app's current condition, shared with app.py.
class State:
    # Whether the user turned warnings off.
    muted: bool = False
    # Whether the camera works (None = not known yet).
    camera_online: bool | None = None
    # Whether Frigate works (None = not known yet).
    frigate_online: bool | None = None
    # The last answer, for "repeat".
    last_reply: str = ""
    # Other small facts app.py keeps.
    extras: dict = field(default_factory=dict)


# Automatic constructor for the class below.
@dataclass
# An answer to be spoken.
class Reply:
    # The sentence.
    text: str
    # Which side to play it on.
    pan: str | None = None


# Answers questions.
class Responder:
    # Set up with everything needed to answer.
    def __init__(
        self,
        cfg: Config,
        world: WorldModel,
        policy: AlertPolicy,
        state: State,
        speaker=None,
        read_sign: Callable[[], str | None] | None = None,
        clock: Callable[[], float] = time.time,
    ):
        # Settings.
        self.cfg = cfg
        # What's in view.
        self.world = world
        # The urgency rules, for sorting.
        self.policy = policy
        # The app's condition.
        self.state = state
        # The voice, for volume, speed and stop.
        self.speaker = speaker
        # The function that reads a sign (None = unavailable).
        self.read_sign_fn = read_sign
        # The function that gives the time (tests replace it).
        self.clock = clock

    # Answer one intent.
    def handle(self, intent: Intent) -> Reply | None:
        # Find the method named after it, e.g. "who" -> _who.
        handler = getattr(self, f"_{intent.name}", None)
        # If there isn't one...
        if handler is None:
            # ...apologize.
            return Reply("Sorry, I didn't catch that. Say help to hear the commands.")
        # If it's a question about the scene, check that the app can see.
        blind = self._cannot_see() if intent.name in SCENE_INTENTS else None
        # If it can't...
        if blind:
            # ...say so. "Nothing in your path" would sound like good news.
            return Reply(blind)
        # Otherwise run it and return its answer.
        return handler(intent)

    # Why the app can't see right now, or None if it can.
    def _cannot_see(self) -> str | None:
        # If Frigate is offline...
        if self.state.frigate_online is False:
            # ...that's why.
            return "I can't see right now. Frigate is offline."
        # If the camera is offline...
        if self.state.camera_online is False:
            # ...that's why.
            return "I can't see right now. The camera is offline."
        # If the camera hasn't been heard from yet...
        if self.state.camera_online is None:
            # ...that's why.
            return "I can't see right now. Waiting for the camera."
        # Otherwise it can see.
        return None

    # ------------------------------------------------------------------ intents

    # Nothing was said.
    def _none(self, intent: Intent) -> Reply | None:
        # Say nothing.
        return None

    # The sentence wasn't understood.
    def _unknown(self, intent: Intent) -> Reply:
        # Apologize and suggest help.
        return Reply("Sorry, I didn't catch that. Say help to hear the commands.")

    # "Help".
    def _help(self, intent: Intent) -> Reply:
        # Read out the commands.
        return Reply(HELP_TEXT)

    # "Stop".
    def _stop_speaking(self, intent: Intent) -> Reply | None:
        # If there's a voice...
        if self.speaker:
            # ...silence it.
            self.speaker.stop()
        # No answer is needed.
        return None

    # "Repeat".
    def _repeat(self, intent: Intent) -> Reply:
        # Say the last answer again, if there is one.
        return Reply(self.state.last_reply or "There's nothing to repeat yet.")

    # "Quiet".
    def _mute(self, intent: Intent) -> Reply:
        # Turn warnings off.
        self.state.muted = True
        # Confirm it.
        return Reply("Alerts off. Say resume to turn them back on.")

    # "Resume".
    def _unmute(self, intent: Intent) -> Reply:
        # Turn warnings on.
        self.state.muted = False
        # Confirm it.
        return Reply("Alerts on.")

    # "Louder" or "softer".
    def _volume(self, intent: Intent) -> Reply:
        # If there's a voice...
        if self.speaker:
            # ...change its volume.
            self.speaker.change_volume(intent.slots.get("change", 0))
        # Confirm it.
        return Reply("Louder." if intent.slots.get("change", 0) > 0 else "Softer.")

    # "Faster" or "slower".
    def _rate(self, intent: Intent) -> Reply:
        # If there's a voice...
        if self.speaker:
            # ...change its speed.
            self.speaker.change_rate(intent.slots.get("change", 0))
        # Confirm it.
        return Reply("Faster." if intent.slots.get("change", 0) > 0 else "Slower.")

    # "Status".
    def _status(self, intent: Intent) -> Reply:
        # The time now.
        now = self.clock()
        # Frigate isn't working.
        if self.state.frigate_online is False:
            # Say so.
            cam = "Frigate is offline."
        # The camera isn't working.
        elif self.state.camera_online is False:
            # Say so.
            cam = "The camera is offline."
        # All is well.
        elif self.state.camera_online:
            # Say so.
            cam = "Camera online."
        # Not known yet.
        else:
            # Say so.
            cam = "Waiting for the camera."
        # Count the known objects in view.
        n = len([o for o in self.world.visible(now) if o.label in self.cfg.objects])
        # Put the count into words.
        tracked = f"Tracking {number(n)} {plural('object', n)}."
        # Are warnings on or off?
        alerts = "Alerts off." if self.state.muted else "Alerts on."
        # Join it all into one answer.
        return Reply(f"{cam} {tracked} {alerts}")

    # "What's ahead": a short summary, most urgent first.
    def _whats_ahead(self, intent: Intent) -> Reply:
        # The time now.
        now = self.clock()
        # What's in view.
        objs = self._relevant(now)
        # If there's nothing...
        if not objs:
            # ...say so.
            return Reply("Nothing detected.")
        # Put the most urgent first.
        objs.sort(key=lambda o: sort_key(o, self.policy, now))
        # Short name for the settings.
        a = self.cfg.alerts
        # Describe the first four.
        parts = [describe(o, self.cfg, o.approaching(now, a.approach_window_s, a.approach_growth))
                 for o in objs[:4]]
        # How many more are there?
        extra = len(objs) - 4
        # If any...
        if extra > 0:
            # ...mention them.
            parts.append(f"And {number(extra)} more.")
        # Speak it from the side of the most urgent object.
        return Reply(" ".join(parts), objs[0].direction)

    # "Who's there".
    def _who(self, intent: Intent) -> Reply:
        # The time now.
        now = self.clock()
        # The side asked about, if any.
        side = intent.slots.get("side")
        # Find the people (on that side).
        people = [o for o in self._relevant(now) if o.label == "person" and (not side or o.direction == side)]
        # If there's nobody...
        if not people:
            # ...say so.
            return Reply("I don't see anyone" + (_on_side(side) if side else "") + ".")
        # Put the most urgent first.
        people.sort(key=lambda o: sort_key(o, self.policy, now))
        # People who were recognized.
        known = [o for o in people if o.name(self.cfg.faces.min_score)]
        # People who weren't.
        unknown = [o for o in people if not o.name(self.cfg.faces.min_score)]
        # Describe up to four known people.
        parts = [describe(o, self.cfg) for o in known[:4]]
        # If there are unknown people:
        if unknown:
            # Just one:
            if len(unknown) == 1:
                # Get that person...
                u = unknown[0]
                # ...and where they are...
                where = ", ".join(x for x in (u.direction, u.range) if x)
                # ...and describe them.
                parts.append(f"One person I don't recognize{', ' + where if where else ''}.")
            # Several:
            else:
                # Just give the number.
                parts.append(f"{number(len(unknown)).capitalize()} people I don't recognize.")
        # Return the answer.
        return Reply(" ".join(parts), people[0].direction)

    # "Where is Jordan".
    def _find_person(self, intent: Intent) -> Reply:
        # The time now.
        now = self.clock()
        # The name asked about.
        name = intent.slots["name"]
        # All known people in view, by lowercase name.
        visible = {n.lower(): o for n, o in self.world.known_names_visible(now).items()}
        # Is this person one of them?
        obj = visible.get(name.lower())
        # If so...
        if obj is not None:
            # ...work out where...
            where = ", ".join(x for x in (obj.direction, obj.range) if x)
            # ...and say so.
            return Reply(f"Yes, {name} is {where or 'in view'}.", obj.direction)
        # If the app can't see, say that first.
        blind = self._cannot_see()
        # As the start of the answer.
        prefix = f"{blind} " if blind else ""
        # Otherwise, have they been seen before?
        seen = next((s for n, s in self.world.last_seen.items() if n.lower() == name.lower()), None)
        # If so...
        if seen is not None:
            # ...recall which side...
            where = f", {seen.direction}" if seen.direction else ""
            # ...and say when.
            return Reply(f"{prefix}I don't see {name} now. Last seen {ago(now - seen.time)}{where}.")
        # Never seen.
        return Reply(f"{prefix}I don't see {name}.")

    # "Where is the chair".
    def _find_object(self, intent: Intent) -> Reply:
        # The time now.
        now = self.clock()
        # The object asked about.
        label = intent.slots["label"]
        # Its spoken name.
        word = self.cfg.objects[label].name if label in self.cfg.objects else label
        # The side asked about, if any.
        side = intent.slots.get("side")
        # Find every match.
        matches = [o for o in self._relevant(now) if o.label == label and (not side or o.direction == side)]
        # If there are none...
        if not matches:
            # ...choose "a" or "an"...
            article = "an" if word[:1].lower() in "aeiou" else "a"
            # ...and say it isn't seen.
            return Reply(f"I don't see {article} {word}" + (_on_side(side) if side else "") + ".")
        # Put the most urgent first.
        matches.sort(key=lambda o: sort_key(o, self.policy, now))
        # Describe up to three.
        parts = [describe(o, self.cfg) for o in matches[:3]]
        # Return the answer.
        return Reply(" ".join(parts), matches[0].direction)

    # "How many people".
    def _count(self, intent: Intent) -> Reply:
        # The time now.
        now = self.clock()
        # What to count.
        label = intent.slots.get("label", "person")
        # Its spoken name.
        word = self.cfg.objects[label].name if label in self.cfg.objects else label
        # Count them.
        n = len([o for o in self._relevant(now) if o.label == label])
        # Use correct grammar.
        verb = "is" if n == 1 else "are"
        # Return e.g. "There are two chairs."
        return Reply(f"There {verb} {number(n)} {plural(word, n)}.")

    # "Describe the room".
    def _describe_scene(self, intent: Intent) -> Reply:
        """Everything in view, side by side: "Ahead: chair, close. On your left: Jordan, near. ..." """
        # The time now.
        now = self.clock()
        # What's in view.
        objs = self._relevant(now)
        # If there's nothing...
        if not objs:
            # ...say so.
            return Reply("Nothing detected.")
        # Most descriptions to give, to keep it short.
        limit = 12
        # The sentences so far, and how many descriptions they hold.
        parts, said = [], 0
        # Go through each direction.
        for side in ("ahead", "left", "right"):
            # The objects on this side.
            here = [o for o in objs if o.direction == side]
            # If there are none...
            if not here:
                # ...say it's empty...
                parts.append(SIDE_NOTHING[side])
                # ...and go to the next side.
                continue
            # Describe them in groups.
            phrases = self._grouped(here, now)
            # Add the heading and the descriptions, within the limit.
            parts.append(f"{SIDE_HEADINGS[side]}: " + " ".join(phrases[: max(1, limit - said)]))
            # Update the count.
            said += len(phrases)
        # Objects with no known direction.
        elsewhere = [o for o in objs if o.direction not in SIDE_HEADINGS]
        # If there are any...
        if elsewhere:
            # ...add them at the end.
            parts.append("Also: " + " ".join(self._grouped(elsewhere, now)))
            # Update the count.
            said += len(elsewhere)
        # If some were left out...
        if said > limit:
            # ...say how many.
            parts.append(f"And {number(said - limit)} more.")
        # Join it into one answer.
        return Reply(" ".join(parts))

    # "What's on my left".
    def _describe_side(self, intent: Intent) -> Reply:
        """What's on one side: "On your left: couch, near. Jordan, far." """
        # The time now.
        now = self.clock()
        # The side asked about.
        side = intent.slots.get("side", "ahead")
        # The objects there.
        here = [o for o in self._relevant(now) if o.direction == side]
        # If there are none...
        if not here:
            # ...say so, from that side.
            return Reply(SIDE_NOTHING.get(side, "Nothing there."), side)
        # Describe up to six groups, from that side.
        return Reply(f"{SIDE_HEADINGS.get(side, side)}: " + " ".join(self._grouped(here, now)[:6]), side)

    # "Is the path clear".
    def _path_clear(self, intent: Intent) -> Reply:
        """Is anything close or near straight ahead? If so, which side is free.

        Worded so it never claims the way is safe: the camera can't see stairs, steps or small objects.
        """
        # The time now.
        now = self.clock()
        # What's in view, ignoring small items.
        objs = [o for o in self._relevant(now) if self.cfg.objects[o.label].kind != "item"]
        # Anything ahead within a few steps.
        blocking = [o for o in objs if o.direction == "ahead" and o.range in ("close", "near")]
        # If nothing is in the way:
        if not blocking:
            # Is there anything farther ahead?
            far = [o for o in objs if o.direction == "ahead"]
            # If so...
            if far:
                # ...find the most important...
                far.sort(key=lambda o: sort_key(o, self.policy, now))
                # ...and mention it.
                return Reply("Nothing I can detect close ahead. Further on: " + describe(far[0], self.cfg))
            # Nothing ahead at all.
            return Reply("Nothing I can detect is in your path.")
        # Otherwise say what's in the way.
        parts = ["Not clear. Ahead:"] + self._grouped(blocking, now)[:3]
        # Find which sides have nothing nearby...
        free = [s for s in ("left", "right")
                # ...by checking every object.
                if not any(o.direction == s and o.range in ("close", "near") for o in objs)]
        # Both sides are free.
        if len(free) == 2:
            # Say so.
            parts.append("Nothing near on your left or right.")
        # One side is free.
        elif free:
            # Say which.
            parts.append(f"Nothing near on your {free[0]}.")
        # Return the answer.
        return Reply(" ".join(parts), "ahead")

    # "Read the sign".
    def _read_sign(self, intent: Intent) -> Reply:
        # Sign reading isn't set up...
        if self.read_sign_fn is None:
            # ...so say so.
            return Reply("Sign reading isn't available.")
        # If there's a voice...
        if self.speaker:
            # ...say "Reading", as it takes a moment.
            self.speaker.say("Reading.", priority=1.5, queue_if_busy=True)
        # Take a picture and read it.
        text = self.read_sign_fn()
        # No picture could be taken.
        if text is None:
            # Say so.
            return Reply("Can't get a picture right now.")
        # Say what was read, if anything.
        return Reply(text if text else "No readable text.")

    # ------------------------------------------------------------------ helpers

    # Describe several objects, combining ones that are alike.
    def _grouped(self, objs: list[TrackedObject], now: float) -> list[str]:
        """Closest first; identical unnamed things at the same range said once with a count.

        [chair close, chair close, Jordan near, person far] ->
        ["Two chairs, close.", "Jordan, near.", "One person I don't recognize, far."]
        """
        # Short name for the settings.
        a = self.cfg.alerts
        # Put the nearest first.
        objs = sorted(objs, key=lambda o: (RANGE_RANK.get(o.range or "far", 3), o.distance_m or 99))
        # The groups: shared description -> objects.
        groups: dict[tuple, list[TrackedObject]] = {}
        # Go through each object.
        for o in objs:
            # Its name, if it's a known person.
            name = o.name(self.cfg.faces.min_score)
            # Is it something that moves, and is it approaching?
            approaching = (self.cfg.objects[o.label].kind == "moving"
                           and o.approaching(now, a.approach_window_s, a.approach_growth))
            # What makes objects alike: type, distance and approaching. Known people are never combined.
            key = (name or o.label, o.range, approaching, o.id if name else "")
            # Add it to its group, making a new one if needed.
            groups.setdefault(key, []).append(o)
        # The finished descriptions.
        out = []
        # Go through each group.
        for (_, rng, approaching, _), members in groups.items():
            # An example from the group, and the group's size.
            o, n = members[0], len(members)
            # Unknown people:
            if o.label == "person" and not o.name(self.cfg.faces.min_score):
                # Say how many.
                who = f"{number(n)} {'person' if n == 1 else 'people'} I don't recognize"
            # A single object:
            elif n == 1:
                # Say its name.
                who = spoken_name(o, self.cfg)
            # Several alike:
            else:
                # Say how many.
                who = f"{number(n)} {plural(spoken_name(o, self.cfg), n)}"
            # Make the first letter a capital.
            who = who[:1].upper() + who[1:]
            # Add "approaching" if it applies.
            bits = [who + (" approaching" if approaching else "")]
            # If the distance is known...
            if rng:
                # ...add it.
                bits.append(rng)
            # Finish the sentence.
            out.append(", ".join(bits) + ".")
        # Return all the descriptions.
        return out

    # The objects worth talking about.
    def _relevant(self, now: float):
        # From everything in view...
        return [
            # ...go through each...
            o for o in self.world.visible(now)
            # ...and keep known types that Frigate is sure enough of.
            if o.label in self.cfg.objects and o.score >= self.cfg.alerts.min_score
        ]


# The ending for "I don't see anyone...".
def _on_side(side: str) -> str:
    # " ahead", " on your left" or " on your right".
    return " ahead" if side == "ahead" else f" on your {side}"


# The names this file offers to other files.
__all__ = ["Responder", "Reply", "State", "spoken_name"]
