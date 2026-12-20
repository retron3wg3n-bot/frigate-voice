# FILE: config.py - every Frigate Voice setting and its default, plus the code that loads config.yaml.
# All other files get their settings from the Config object built here.
"""Settings, loaded from a YAML file. Every value has a working default."""
# Let newer type hints such as "str | None" work without being evaluated when the file loads.
from __future__ import annotations

# Standard logging, used to warn about misspelled settings.
import logging
# dataclass builds simple settings classes; field gives a default made fresh each time; fields lists a class's
# settings.
from dataclasses import dataclass, field, fields
# Path handles file and folder locations.
from pathlib import Path
# Any is the type hint for "any kind of value".
from typing import Any

# PyYAML: reads the config.yaml file.
import yaml

# This file's logger; its messages are labelled with the module name.
log = logging.getLogger(__name__)

# The three directions the app can speak.
DIRECTIONS = ("left", "ahead", "right")
# The three distances the app can speak, nearest first (world.py relies on this order).
RANGES = ("close", "near", "far")


# @dataclass writes the class's constructor automatically from the fields listed below.
@dataclass
# Settings for reaching Frigate and understanding its camera picture.
class FrigateCfg:
    # Address of the MQTT broker (Mosquitto); 127.0.0.1 is this same computer.
    mqtt_host: str = "127.0.0.1"
    # Network port of the MQTT broker (1883 is the MQTT standard).
    mqtt_port: int = 1883
    # MQTT username, if the broker requires one.
    mqtt_user: str | None = None
    # MQTT password, if the broker requires one.
    mqtt_password: str | None = None
    # First word of every Frigate MQTT topic, e.g. "frigate/events".
    topic_prefix: str = "frigate"
    # Web address of Frigate's API, used for face names, statistics and camera pictures.
    api_url: str = "http://127.0.0.1:5000"     # Frigate's internal API (no login)
    # Web address of go2rtc, the video server built into Frigate.
    go2rtc_url: str = "http://127.0.0.1:1984"  # for full-resolution frames
    # Name of the camera to listen to; must match the name in Frigate.
    camera: str = "front_door"
    # Width in pixels of the picture Frigate detects on; used to turn box pixels into fractions.
    detect_width: int = 896                   # must match Frigate's detect size
    # Height in pixels of that same picture.
    detect_height: int = 512
    # The camera's vertical viewing angle, used to estimate distance.
    vertical_fov_deg: float = 60.0             # calibrate on your camera
    # How many seconds to keep a moving object after its last update.
    stale_s: float = 30.0                      # forget a moving object after this long without news
    # Whether to swap left and right.
    mirror: bool = False                       # True if the camera faces the user: swaps left and right
    # Whether to ask Frigate at start-up what is already in view.
    seed_from_api: bool = True                 # load objects already in view (furniture) from Frigate's API


# Automatic constructor for the class below.
@dataclass
# What the app knows about one type of object.
class ObjectInfo:
    # The word spoken for this object.
    name: str                  # how it is spoken
    # The category, which decides whether it can trigger warnings.
    kind: str = "obstacle"     # "moving", "obstacle", or "item" (findable, never warned about)
    # Typical real height in metres, used to estimate distance (None = don't estimate).
    height_m: float | None = None


# Labels from the COCO set that Frigate's default and YOLO models know, chosen for getting around
# a house. Frigate must also track them (objects.track in Frigate's config.yml).
# Table of every object the app knows: Frigate's label -> ObjectInfo(spoken name, kind, height in metres).
DEFAULT_OBJECTS: dict[str, ObjectInfo] = {
    # moving: people, pets, vehicles
    # People: 1.7 m tall on average.
    "person": ObjectInfo("person", "moving", 1.7),
    # Dogs.
    "dog": ObjectInfo("dog", "moving", 0.6),
    # Cats.
    "cat": ObjectInfo("cat", "moving", 0.3),
    # Bicycles.
    "bicycle": ObjectInfo("bicycle", "moving", 1.1),
    # Cars.
    "car": ObjectInfo("car", "moving", 1.5),
    # obstacles: furniture and things on the floor that can be walked into
    # Chairs.
    "chair": ObjectInfo("chair", "obstacle", 0.9),
    # Couches.
    "couch": ObjectInfo("couch", "obstacle", 0.8),
    # Beds.
    "bed": ObjectInfo("bed", "obstacle", 0.6),
    # Frigate calls it "dining table"; the app says "table".
    "dining table": ObjectInfo("table", "obstacle", 0.75),
    # Benches.
    "bench": ObjectInfo("bench", "obstacle", 0.8),
    # Toilets.
    "toilet": ObjectInfo("toilet", "obstacle", 0.75),
    # Sinks; no height, so no distance estimate.
    "sink": ObjectInfo("sink", "obstacle", None),
    # Frigate calls it "refrigerator"; the app says "fridge".
    "refrigerator": ObjectInfo("fridge", "obstacle", 1.7),
    # Ovens.
    "oven": ObjectInfo("oven", "obstacle", 0.9),
    # Televisions; spoken as "TV".
    "tv": ObjectInfo("TV", "obstacle", None),
    # Frigate calls it "potted plant"; the app says "plant".
    "potted plant": ObjectInfo("plant", "obstacle", 0.6),
    # Backpacks left on the floor.
    "backpack": ObjectInfo("backpack", "obstacle", 0.5),
    # Suitcases.
    "suitcase": ObjectInfo("suitcase", "obstacle", 0.6),
    # Handbags.
    "handbag": ObjectInfo("handbag", "obstacle", 0.3),
    # Umbrellas.
    "umbrella": ObjectInfo("umbrella", "obstacle", None),
    # items: findable on request and part of a full description, never an automatic warning
    # Microwaves.
    "microwave": ObjectInfo("microwave", "item", None),
    # Laptops.
    "laptop": ObjectInfo("laptop", "item", None),
    # Frigate calls it "cell phone"; the app says "phone".
    "cell phone": ObjectInfo("phone", "item", None),
    # Remote controls.
    "remote": ObjectInfo("remote", "item", None),
    # Cups and mugs.
    "cup": ObjectInfo("cup", "item", None),
    # Bottles.
    "bottle": ObjectInfo("bottle", "item", None),
    # Bowls.
    "bowl": ObjectInfo("bowl", "item", None),
    # Books.
    "book": ObjectInfo("book", "item", None),
    # Clocks.
    "clock": ObjectInfo("clock", "item", None),
    # Vases.
    "vase": ObjectInfo("vase", "item", None),
    # Teddy bears.
    "teddy bear": ObjectInfo("teddy bear", "item", None),
}

# Frigate zone name -> (direction, range). Default: a 3x3 grid named like "left_close".
# Table translating Frigate zone names into a spoken direction and distance.
DEFAULT_ZONES: dict[str, tuple[str, str]] = {
    # Build all nine combinations, e.g. "left_close" -> ("left", "close").
    f"{d}_{r}": (d, r) for d in DIRECTIONS for r in RANGES
}


# Automatic constructor for the class below.
@dataclass
# Settings for recognizing people by face.
class FacesCfg:
    # How sure (0 to 1) a face match must be before the name is spoken.
    min_score: float = 0.8           # use a face update's name before Frigate sets sub_label
    # Whether to say when a known person appears.
    announce_arrivals: bool = True   # "Jordan is here, left."
    # Seconds before the same person's arrival may be announced again.
    arrival_cooldown_s: float = 60.0
    # Names typed into config.yaml by hand.
    known_names: list[str] = field(default_factory=list)  # used if Frigate's face list is unavailable


# Automatic constructor for the class below.
@dataclass
# Settings for automatic spoken warnings.
class AlertsCfg:
    # Master on/off switch for warnings.
    enabled: bool = True
    # Seconds before the same object is warned about again.
    cooldown_s: float = 6.0
    # Most warnings spoken per minute (urgent ones are exempt).
    max_per_minute: int = 20
    # Ignore objects Frigate is less sure of than this (0 to 1).
    min_score: float = 0.6
    left_edge: float = 0.35          # box centre x below this = left (fallback when no zone)
    # Box centre to the right of this fraction of the picture = right; between the two = ahead.
    right_edge: float = 0.65
    # Nearer than this many metres counts as "close".
    close_m: float = 1.5
    # Nearer than this many metres counts as "near"; anything else is "far".
    near_m: float = 3.0
    # How many seconds back to look when deciding if something is approaching.
    approach_window_s: float = 3.0
    # A box that grew by this factor (1.15 = 15% taller) means it is approaching.
    approach_growth: float = 1.15
    # Oldest camera frame, in seconds, that may still cause a warning.
    max_age_s: float = 2.0           # drop warnings about older frames; 0 disables


# Automatic constructor for the class below.
@dataclass
# Settings for the spoken voice.
class SpeechOutCfg:
    # Which text-to-speech program to use; "auto" tries each in turn.
    engine: str = "auto"             # auto | piper | espeak | pyttsx3 | print
    # Name of the Piper program.
    piper_binary: str = "piper"
    # Path to the Piper voice file, if Piper is used.
    piper_model: str | None = None
    # Speaking speed in words per minute.
    rate_wpm: int = 175
    # Loudness, where 1.0 is full volume.
    volume: float = 1.0
    # Whether to play sound on the side the object is on.
    pan: bool = True
    # How loud the opposite ear is when panned (0.25 = a quarter).
    far_ear_gain: float = 0.25
    # Which speaker or headset to use (None = system default).
    output_device: str | int | None = None
    # Whether to play the short beeps when listening starts and stops.
    earcons: bool = True


# Automatic constructor for the class below.
@dataclass
# Settings for voice commands.
class SpeechInCfg:
    # How commands are entered: by voice, by typing, or not at all.
    engine: str = "vosk"             # vosk | text | none
    # Folder of the Vosk speech recognition model.
    vosk_model: str = "models/vosk-model-small-en-us-0.15"
    # How listening is started: by a key or by a spoken word.
    mode: str = "push_to_talk"       # push_to_talk | wake_word
    # Keys that start listening; "lambda" gives each settings object its own new list.
    ptt_keys: list[str] = field(default_factory=lambda: ["f9", "page_down"])
    # The word that starts listening in wake_word mode.
    wake_word: str = "assistant"
    # How many seconds to listen after the key or wake word.
    listen_seconds: float = 6.0
    # Which microphone to use (None = system default).
    input_device: str | int | None = None


# Automatic constructor for the class below.
@dataclass
# Settings for reading signs aloud.
class SignCfg:
    # Whether sign reading is on.
    enabled: bool = True
    # Most words to read from one sign.
    max_words: int = 15
    # Skip words Tesseract is less sure of than this (0 to 100).
    min_confidence: int = 60
    # Location of the Tesseract program, if it isn't found automatically.
    tesseract_cmd: str | None = None


# Automatic constructor for the class below.
@dataclass
# The complete settings: one object holding all the groups above.
class Config:
    # Frigate connection settings.
    frigate: FrigateCfg = field(default_factory=FrigateCfg)
    # Known objects; copied so that changes don't alter the default table.
    objects: dict[str, ObjectInfo] = field(default_factory=lambda: dict(DEFAULT_OBJECTS))
    # Zone translations; also copied.
    zones: dict[str, tuple[str, str]] = field(default_factory=lambda: dict(DEFAULT_ZONES))
    # Face settings.
    faces: FacesCfg = field(default_factory=FacesCfg)
    # Warning settings.
    alerts: AlertsCfg = field(default_factory=AlertsCfg)
    # Voice output settings.
    speech_out: SpeechOutCfg = field(default_factory=SpeechOutCfg)
    # Voice input settings.
    speech_in: SpeechInCfg = field(default_factory=SpeechInCfg)
    # Sign reading settings.
    sign_reading: SignCfg = field(default_factory=SignCfg)
    # Folder where the daily logs are saved.
    log_dir: str = "logs"
    # Remembers which file was loaded, for messages and for finding relative paths.
    source: str | None = None        # settings file this came from (None = defaults)


# The project's main folder (two levels up from this file).
PROJECT_DIR = Path(__file__).resolve().parent.parent


# Turn a file name from the settings into a full path.
def resolve_path(value: str | None, base: Path | None = None) -> str | None:
    """Find a relative file or folder no matter which folder the app was started from.

    Tries, in order: as given (current folder), next to the settings file, the project folder.
    Returns the first that exists, or the settings-file/project version if none exist yet.
    """
    # Nothing was set...
    if not value:
        # ...so return it unchanged.
        return value
    # Make it a Path, replacing "~" with the home folder.
    p = Path(value).expanduser()
    # Already a full path...
    if p.is_absolute():
        # ...so use it as it is.
        return str(p)
    # First place to look: the folder the app was started from.
    candidates = [Path.cwd() / p]
    # If a settings file was loaded...
    if base is not None:
        # ...look in its folder second.
        candidates.append(base / p)
    # Look in the project folder last.
    candidates.append(PROJECT_DIR / p)
    # Check each place in order.
    for c in candidates:
        # If something exists there...
        if c.exists():
            # ...return its full path.
            return str(c.resolve())
    # Nothing found: return where it was expected, so error messages show a useful path.
    return str((base or PROJECT_DIR) / p)


# Build one settings group from its section of config.yaml.
def _build(cls, data: dict[str, Any] | None, section: str):
    # Treat a missing section as empty, so defaults apply.
    data = data or {}
    # The setting names this class accepts.
    known = {f.name for f in fields(cls)}
    # Check every setting the user wrote.
    for key in data:
        # If it isn't a real setting (probably a typo)...
        if key not in known:
            # ...warn about it rather than crash.
            log.warning("Unknown setting %s.%s (ignored)", section, key)
    # Create the settings object from only the valid entries.
    return cls(**{k: v for k, v in data.items() if k in known})


# Load the settings file and tidy its paths. Called by app.py at start-up.
def load_config(path: str | Path | None) -> Config:
    # Read the file (or the defaults).
    cfg = _load(path)
    # The folder containing the settings file, if there is one.
    base = Path(cfg.source).resolve().parent if cfg.source else None
    # Make the speech model path a full path.
    cfg.speech_in.vosk_model = resolve_path(cfg.speech_in.vosk_model, base)
    # Make the Piper voice path a full path.
    cfg.speech_out.piper_model = resolve_path(cfg.speech_out.piper_model, base)
    # Make the log folder a full path unless it already is one.
    cfg.log_dir = resolve_path(cfg.log_dir, base) if not Path(cfg.log_dir).is_absolute() else cfg.log_dir
    # Hand back the finished settings.
    return cfg


# Read the YAML file into a Config object.
def _load(path: str | Path | None) -> Config:
    # No settings file...
    if path is None:
        # ...so use the defaults for everything.
        return Config()
    # Read the file as YAML ("safe" never runs code from it); an empty file becomes {}.
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    # Build the settings from each section of the file.
    cfg = Config(
        # The "frigate:" section.
        frigate=_build(FrigateCfg, raw.get("frigate"), "frigate"),
        # The "faces:" section.
        faces=_build(FacesCfg, raw.get("faces"), "faces"),
        # The "alerts:" section.
        alerts=_build(AlertsCfg, raw.get("alerts"), "alerts"),
        # The "speech_out:" section.
        speech_out=_build(SpeechOutCfg, raw.get("speech_out"), "speech_out"),
        # The "speech_in:" section.
        speech_in=_build(SpeechInCfg, raw.get("speech_in"), "speech_in"),
        # The "sign_reading:" section.
        sign_reading=_build(SignCfg, raw.get("sign_reading"), "sign_reading"),
        # The log folder, or "logs" if not given.
        log_dir=raw.get("log_dir", "logs"),
        # Remember where the settings came from.
        source=str(path),
    )
    # If the user listed their own objects...
    if "objects" in raw:
        # ...they replace the default table.
        cfg.objects = {
            # Accept either full details or just a spoken name for each object.
            label: ObjectInfo(**(spec if isinstance(spec, dict) else {"name": str(spec)}))
            # Go through every object in the list.
            for label, spec in raw["objects"].items()
        }
    # If the user defined their own zones...
    if "zones" in raw:
        # ...start an empty zone table.
        zones = {}
        # Go through each zone.
        for name, value in raw["zones"].items():
            # Split its value into a direction and a distance.
            direction, rng = value
            # If either word isn't one the app knows...
            if direction not in DIRECTIONS or rng not in RANGES:
                # ...stop with a clear error message.
                raise ValueError(f"zones.{name}: expected [left|ahead|right, close|near|far], got {value}")
            # Otherwise save the zone.
            zones[name] = (direction, rng)
        # Use the user's zones instead of the defaults.
        cfg.zones = zones
    # Return the loaded settings.
    return cfg
