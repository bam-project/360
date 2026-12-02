"""Numbered capture folders and saved UI preferences, without Streamlit dependencies."""

import json
from pathlib import Path


DEFAULT_PICTURE_COUNT = 24
MIN_PICTURE_COUNT = 2
MAX_PICTURE_COUNT = 120
DEFAULT_TILT_STEPS = 2
MAX_TILT_STEPS = 10
DEFAULT_PAN_PASSES = DEFAULT_TILT_STEPS + 1

DEFAULT_SETTINGS = {
    "picture_count": DEFAULT_PICTURE_COUNT,
    "esp32_url": "http://192.168.4.1",
    "min_zoom": 50,
    "start_zoom": 55,
    "max_zoom": 100,
    "scroll_zoom": False,
    "viewer_height": 360,
    "pan_pulse": 1550,
    "tilt_pulse": 1550,
    "move_duration": 250,
    "tilt_duration": 250,
    "tilt_steps": DEFAULT_TILT_STEPS,
    "swap_axes": False,
    "sift_ratio": 0.7,
}


# ---- JSON FILES ----

# Write JSON through a temporary file so interrupted writes don't erase the original.
def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2))
    temporary.replace(path)


# Read a JSON object, returning an empty object for a missing file.
def read_json(path):
    path = Path(path)
    if not path.exists():
        return {}
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise ValueError(f"Expected settings object in {path.name}")
    return data


# Load saved settings over the defaults.
def load_settings(path):
    settings = DEFAULT_SETTINGS.copy()
    settings.update(read_json(path))
    return settings




# ---- NUMBERED CAPTURE SETS ----

# List numbered folders in numeric order.
def list_sets(pictures_folder):
    folder = Path(pictures_folder)
    if not folder.exists():
        return []
    folders = []
    for path in folder.iterdir():
        if not path.is_dir():
            continue
        if not path.name.isdigit():
            continue
        folders.append(path)
    return sorted(folders, key=lambda path: int(path.name))


# Allocate a new folder without overwriting any previous capture set.
def create_set(pictures_folder, picture_count=DEFAULT_PICTURE_COUNT, pan_passes=1):
    validate_picture_count(picture_count)
    validate_pan_passes(pan_passes)
    folder = Path(pictures_folder)
    folder.mkdir(parents=True, exist_ok=True)
    existing = list_sets(folder)
    number = 1
    if existing:
        number = int(existing[-1].name) + 1

    while True:
        destination = folder / f"{number:03d}"
        try:
            destination.mkdir()
            write_json(destination / "set.json", {
                "picture_count": picture_count, "pan_passes": pan_passes,
            })
            return destination
        except FileExistsError:
            number += 1


# Return saved numbered pictures, ignoring panorama output and metadata files.
def list_pictures(set_folder):
    pictures = []
    for path in Path(set_folder).glob("*.jpg"):
        if not path.is_file():
            continue
        if not path.stem.isdigit():
            continue
        if int(path.stem) <= 0:
            continue
        pictures.append(path)
    return sorted(pictures, key=lambda path: int(path.stem))


# Reject invalid counts before creating folders or starting hardware requests.
def validate_picture_count(picture_count):
    if type(picture_count) is not int:
        raise ValueError("Picture count must be a whole number")

    if picture_count < MIN_PICTURE_COUNT:
        raise ValueError(f"Picture count must be at least {MIN_PICTURE_COUNT}")

    if picture_count > MAX_PICTURE_COUNT:
        raise ValueError(f"Picture count must be at most {MAX_PICTURE_COUNT}")

    return picture_count


# Validate the number of pan sequences, including the initial position before tilting.
def validate_pan_passes(pan_passes):
    if type(pan_passes) is not int:
        raise ValueError("Pan sequences must be a whole number")

    if pan_passes < 1:
        raise ValueError("At least one pan sequence is required")

    if pan_passes > MAX_TILT_STEPS + 1:
        raise ValueError(f"Pan sequences must be at most {MAX_TILT_STEPS + 1}")
    return pan_passes


# Read the total target; older sets retain their original single-pass layout.
def get_picture_count(set_folder):
    metadata = read_json(Path(set_folder) / "set.json")
    count = validate_picture_count(metadata.get("picture_count", 12))
    passes = validate_pan_passes(metadata.get("pan_passes", 1))
    return count * passes


QUICK_LOOKUP = """
QUICK LOOKUP

SETTINGS AND JSON
    DEFAULT_SETTINGS     -> Initial ESP32 address, viewer options, and motor test values.
    picture_count        -> Pictures per pan sequence; default 24, adjustable from 2 to 120.
    tilt_steps           -> Tilt movements between pan sequences; default 2, range 0–10.
    pan_passes           -> One initial pan sequence plus one for each tilt step.
    tilt_duration        -> Duration in milliseconds of each tilt step and manual tilt test.
    load_settings        -> Combines defaults with values saved on this computer.
    read_json            -> Reads a JSON object; missing file returns an empty dictionary.
    write_json           -> Writes a temporary JSON file, then replaces the destination.
    settings.json        -> Persistent connection, zoom, height, and movement preferences.
    sift_ratio           -> SIFT ratio test, default 0.7; independent of the former confidence setting.

CAPTURE FOLDERS
    create_set           -> Allocates 001, 002, 003, ... without overwriting a folder.
    list_sets            -> Returns numbered folders in numeric order.
    list_pictures        -> Returns all numbered JPEGs in capture order.
    get_picture_count    -> Total target: pictures per sequence multiplied by pan_passes.
    validate_picture_count -> Requires an integer from 2 through 120.
    pictures/001/        -> One capture set, including its panorama and metadata.

FILES INSIDE A SET
    1.jpg ... N.jpg       -> Original input pictures, up to the chosen target.
    set.json             -> Pictures per sequence and number of sequences; older sets use one.
    panorama.png         -> Stitched image, possibly using only a subset of the pictures.
    panorama.json        -> Projection, matching settings, excluded pictures, and viewer availability.
    stitch_state.json    -> Attempted input hash and stitching outcome.
"""
