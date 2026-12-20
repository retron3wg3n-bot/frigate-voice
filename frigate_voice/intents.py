# FILE: intents.py - works out what the user is asking for from the words they said.
# Example: "where is Jordan" becomes the intent find_person with name = Jordan. responder.py then answers it.
"""Turns a spoken sentence into an intent such as who, find_person or read_sign.

Rule-based on purpose: predictable, fast, offline, and easy to extend. The same rules
produce the phrase list that constrains the speech recogniser (better accuracy).
"""
# Allow newer type hints on all supported Python versions.
from __future__ import annotations

# Finds similar spellings, for misheard names.
import difflib
# Regular expressions: searching text for patterns.
import re
# For building simple data classes.
from dataclasses import dataclass, field

# Short forms and their full forms, so the rules below only need to check one version.
CONTRACTIONS = {
    "what's": "what is", "who's": "who is", "where's": "where is", "there's": "there is",
    "it's": "it is", "that's": "that is", "can't": "cannot", "don't": "do not",
    "i'm": "i am", "whats": "what is", "whos": "who is", "wheres": "where is",
}

# (Many spoken words can mean the same Frigate label.)
# Spoken words -> Frigate label
# Table used to find which object the user is talking about.
OBJECT_WORDS = {
    # Words meaning a person.
    "person": "person", "people": "person", "persons": "person", "someone": "person",
    "somebody": "person", "anyone": "person", "anybody": "person", "man": "person",
    "woman": "person", "men": "person", "women": "person",
    # Words meaning a chair.
    "chair": "chair", "chairs": "chair", "seat": "chair",
    # Words meaning a table.
    "table": "dining table", "tables": "dining table", "desk": "dining table",
    # Words meaning a couch.
    "couch": "couch", "sofa": "couch", "couches": "couch",
    # Words meaning a bench.
    "bench": "bench", "benches": "bench",
    # Words meaning a plant.
    "plant": "potted plant", "plants": "potted plant",
    # Words meaning a bag.
    "backpack": "backpack", "bag": "backpack", "backpacks": "backpack",
    # Words meaning a suitcase.
    "suitcase": "suitcase", "luggage": "suitcase", "suitcases": "suitcase",
    # Words meaning a bicycle.
    "bicycle": "bicycle", "bike": "bicycle", "bicycles": "bicycle", "bikes": "bicycle",
    # Animals and cars.
    "dog": "dog", "dogs": "dog", "cat": "cat", "cats": "cat", "car": "car", "cars": "car",
    # around the house
    # Words meaning a bed.
    "bed": "bed", "beds": "bed",
    # Words meaning a toilet.
    "toilet": "toilet", "toilets": "toilet",
    # Words meaning a sink.
    "sink": "sink", "sinks": "sink",
    # Words meaning a fridge.
    "fridge": "refrigerator", "fridges": "refrigerator", "refrigerator": "refrigerator",
    # Kitchen appliances.
    "oven": "oven", "stove": "oven", "microwave": "microwave",
    # Words meaning a television.
    "tv": "tv", "television": "tv", "telly": "tv",
    # Words meaning a laptop.
    "laptop": "laptop", "laptops": "laptop", "computer": "laptop",
    # Words meaning a phone.
    "phone": "cell phone", "phones": "cell phone", "cellphone": "cell phone", "mobile": "cell phone",
    # Words meaning a remote control.
    "remote": "remote", "remotes": "remote",
    # Words meaning a cup.
    "cup": "cup", "cups": "cup", "mug": "cup", "mugs": "cup",
    # Bottles and bowls.
    "bottle": "bottle", "bottles": "bottle", "bowl": "bowl", "bowls": "bowl",
    # Books, clocks and vases.
    "book": "book", "books": "book", "clock": "clock", "vase": "vase",
    # Other belongings.
    "umbrella": "umbrella", "handbag": "handbag", "purse": "handbag", "teddy": "teddy bear",
}

# Pattern that finds "on my left", "to the right", "left side" and similar.
SIDE_PATTERN = re.compile(r"\b(?:on|to|at) (?:my|the|your) (left|right)\b|\b(left|right) side\b")
# Pattern that finds "straight ahead" or "directly ahead".
AHEAD_PATTERN = re.compile(r"\b(?:straight|directly) ahead\b")

# What the app says when the user asks for help.
HELP_TEXT = (
    "You can say: what's ahead, describe the room, what's on my left, or right, "
    "is the path clear, who's there, where is, followed by a name or an object, "
    "how many people, read the sign, repeat, quiet, resume, louder, softer, faster, slower, "
    "or status."
)


# Automatic constructor for the class below.
@dataclass
# The result of understanding one sentence.
class Intent:
    # What the user wants, e.g. "who"; responder.py has a method of the same name.
    name: str
    # Extra details, e.g. {"name": "Jordan"}.
    slots: dict = field(default_factory=dict)
    # The cleaned-up words that were heard.
    text: str = ""


# Clean up a sentence so it is easy to match.
def normalize(text: str) -> str:
    # Make it lowercase and trim the spaces at the ends.
    t = text.lower().strip()
    # Replace punctuation, except apostrophes, with spaces.
    t = re.sub(r"[^\w\s']", " ", t)
    # Split into words, expanding any short forms.
    words = [CONTRACTIONS.get(w, w) for w in t.split()]
    # Join back together with single spaces.
    return " ".join(" ".join(words).split())


# True if the sentence contains any of the given phrases.
def _has(t: str, *phrases: str) -> bool:
    # Look for each as whole words (so "quiet" doesn't match inside "quieter").
    return any(re.search(rf"\b{re.escape(p)}\b", t) for p in phrases)


# Understands spoken sentences.
class IntentParser:
    # names: people who can be asked about. wake_word: e.g. "assistant".
    def __init__(self, names: list[str] | None = None, wake_word: str | None = None):
        # Start with no names.
        self.names: list[str] = []
        # Store the wake word in lowercase (empty if there is none).
        self.wake_word = (wake_word or "").lower().strip()
        # Load the names given.
        self.set_names(names or [])

    # Replace the list of names (also called when new faces are added in Frigate).
    def set_names(self, names: list[str]) -> None:
        # Remove blanks and repeats, and sort alphabetically.
        self.names = sorted({n.strip() for n in names if n and n.strip()}, key=str.lower)

    # Look for a known person's name in the sentence.
    def _find_name(self, t: str) -> str | None:
        # Split the sentence into words.
        words = t.split()
        # Map lowercase names to their proper spelling.
        lower = {n.lower(): n for n in self.names}
        # First try for an exact match.
        for n_lower, n in lower.items():  # exact, including multi-word names
            # If the name appears as a whole word...
            if re.search(rf"\b{re.escape(n_lower)}\b", t):
                # ...return its proper spelling.
                return n
        # Then try for a near match, in case speech recognition misspelled it.
        for w in words:  # close spelling, e.g. "jordn" -> "Jordan"
            # Find a name at least 85% similar to this word.
            match = difflib.get_close_matches(w, list(lower), n=1, cutoff=0.85)
            # If there is one...
            if match:
                # ...return it.
                return lower[match[0]]
        # No name found.
        return None

    # A static method doesn't use any of the parser's own data.
    @staticmethod
    # Look for a direction in the sentence.
    def _find_side(t: str) -> str | None:
        """"on my left" -> left, "to the right" / "right side" -> right, "straight ahead" -> ahead."""
        # Search for left or right.
        m = SIDE_PATTERN.search(t)
        # If found...
        if m:
            # ...return whichever half of the pattern matched.
            return m.group(1) or m.group(2)
        # Search for "straight ahead".
        if AHEAD_PATTERN.search(t):
            # Found it.
            return "ahead"
        # No direction mentioned.
        return None

    # Doesn't use the parser's own data.
    @staticmethod
    # Look for an object in the sentence.
    def _find_object(t: str) -> str | None:
        # Check each word.
        for w in t.split():
            # If it's a known object word...
            if w in OBJECT_WORDS:
                # ...return Frigate's label for it.
                return OBJECT_WORDS[w]
        # No object mentioned.
        return None

    # Main function: turn a sentence into an Intent. Rules are tried in order and the first match wins.
    def parse(self, text: str) -> Intent:
        # Clean up the sentence.
        t = normalize(text)
        # If it starts with the wake word...
        if self.wake_word and t.startswith(self.wake_word):
            # ...remove it.
            t = t[len(self.wake_word):].strip()
        # Shortcut for building the Intent to return.
        it = lambda intent_name, **slots: Intent(intent_name, slots, t)  # noqa: E731

        # Nothing was said.
        if not t:
            # Do nothing.
            return it("none")
        # The user wants the app to stop talking.
        if t in ("stop", "cancel", "shush", "stop talking", "never mind", "nevermind"):
            # Cut off the current speech.
            return it("stop_speaking")
        # The user wants to know the commands.
        if _has(t, "help", "what can i say", "commands", "options"):
            # Read the help text.
            return it("help")
        # The user missed the last answer.
        if _has(t, "repeat", "say again", "say that again", "what did you say", "pardon", "come again"):
            # Say it again.
            return it("repeat")
        # The user wants warnings on ("unmute" is checked before "mute").
        if _has(t, "unmute", "resume", "start alerts", "alerts on", "turn on alerts", "warnings on"):
            # Turn warnings on.
            return it("unmute")
        # The user wants silence.
        if _has(t, "quiet", "mute", "stop alerts", "pause alerts", "alerts off", "silence",
                "turn off alerts", "warnings off"):
            # Turn warnings off.
            return it("mute")
        # The user wants more volume.
        if _has(t, "louder", "volume up", "speak up"):
            # Turn it up one step.
            return it("volume", change=+1)
        # The user wants less volume.
        if _has(t, "softer", "quieter", "volume down", "lower"):
            # Turn it down one step.
            return it("volume", change=-1)
        # The user wants faster speech.
        if _has(t, "faster", "speed up"):
            # Speed up one step.
            return it("rate", change=+1)
        # The user wants slower speech.
        if _has(t, "slower", "slow down"):
            # Slow down one step.
            return it("rate", change=-1)
        # The user wants text read aloud.
        if _has(t, "read", "sign", "what does it say", "what does that say", "text"):
            # Read a sign from the camera.
            return it("read_sign")
        # The user asks if the system is working.
        if _has(t, "status", "are you working", "camera on", "camera working", "system check",
                "are you there", "are you on"):
            # Report the status.
            return it("status")
        # The user wants a number.
        if t.startswith("how many") or _has(t, "count"):
            # Count the object mentioned, or people if none was.
            return it("count", label=self._find_object(t) or "person")

        # The user asks if they can walk forward.
        if _has(t, "path clear", "is it clear", "way clear", "clear ahead", "clear path", "in my way",
                "in the way", "blocking", "can i walk", "can i go", "safe to walk", "is it safe"):
            # Check the path.
            return it("path_clear")

        # Was a person's name mentioned?
        name = self._find_name(t)
        # If so...
        if name:
            # ...find that person.
            return it("find_person", name=name)
        # Was a side mentioned?
        side = self._find_side(t)
        # If so, include it as an extra detail.
        side_slot = {"side": side} if side else {}
        # The user asks who is there.
        if _has(t, "who"):
            # List the people.
            return it("who", **side_slot)
        # Was an object mentioned?
        label = self._find_object(t)
        # An object (not a person) along with a searching word...
        if label and label != "person" and _has(t, "where", "is there", "are there", "any", "find",
                                                   "see", "locate", "look for"):
            # ...means find that object.
            return it("find_object", label=label, **side_slot)
        # A person word along with a question...
        if label == "person" and _has(t, "is there", "are there", "any", "see", "anyone", "anybody"):
            # ...means "who is there".
            return it("who", **side_slot)
        # Only a side was mentioned...
        if side:
            # ...so describe that side.
            return it("describe_side", side=side)
        # The user wants everything described.
        if _has(t, "everything", "the room", "this room", "the scene", "in detail", "full description",
                "describe all", "all around", "whole"):
            # Describe the whole view.
            return it("describe_scene")
        # The user asks what is around in general.
        if _has(t, "what is ahead", "what do you see", "what can you see", "what is around",
                "describe", "what is in front", "in front of me", "look", "scan", "surroundings",
                "what is there", "ahead", "around me"):
            # Give the short summary.
            return it("whats_ahead")
        # An object was mentioned with no other clue...
        if label:
            # ...so look for it.
            return it("find_object", label=label, **side_slot)
        # No rule matched.
        return it("unknown")

    # List the words the speech recogniser should listen for. Used by speech_in.py.
    def vocabulary(self) -> list[str]:
        """Phrases for the speech recogniser's grammar (restricts it to words we understand)."""
        # Common commands and the smaller words that join them.
        phrases = [
            "what is ahead", "what's ahead", "what do you see", "what can you see", "describe",
            "what is in front of me", "who is there", "who's there", "who do you see",
            "who is in front of me", "is anyone there", "where is", "where is the", "is there a",
            "find the", "can you see", "do you see", "how many people", "how many",
            "read the sign", "read this", "what does it say", "repeat", "say that again",
            "quiet", "be quiet", "mute", "stop alerts", "resume", "unmute", "start alerts",
            "louder", "softer", "faster", "slower", "status", "is the camera working",
            "help", "what can i say", "stop", "cancel", "is", "here", "a", "an", "the",
            "describe the room", "describe everything", "tell me everything", "what is in the room",
            "what is on my left", "what is on my right", "what's on my left", "what's on my right",
            "on my left", "on my right", "to my left", "to my right", "left", "right", "side",
            "straight ahead", "is the path clear", "is it clear", "is the way clear",
            "can i walk forward", "anything in my way", "in my way", "in the way",
            "are", "there", "any", "anything", "my", "me", "in", "on", "to", "of", "room", "where",
        ]
        # Add every object word.
        phrases += sorted(set(OBJECT_WORDS))
        # Add every known person's name.
        phrases += [n.lower() for n in self.names]
        # If there is a wake word...
        if self.wake_word:
            # ...add that too.
            phrases.append(self.wake_word)
        # Return the list sorted, without repeats.
        return sorted(set(phrases))
