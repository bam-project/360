"""Save numbered pictures as a SIFT spherical panorama; no hardware or UI calls."""

from hashlib import sha256
from pathlib import Path
from math import isfinite
import json

import cv2

from storage import get_picture_count, validate_picture_count
from spherical_stitching import stitch_spherical

ALGORITHM_VERSION = "sift-spherical-v1"


# ---- FIND THE INPUT PICTURES ----

# Return the numbered images in numeric order, rejecting an incomplete set.
def get_picture_paths(pictures_folder, picture_count=None):
    folder = Path(pictures_folder)
    if picture_count is None:
        picture_count = get_picture_count(folder)
    else:
        picture_count = validate_picture_count(picture_count)
    paths = []

    for number in range(1, picture_count + 1):
        image_path = folder / f"{number}.jpg"

        if not image_path.is_file():
            raise ValueError(f"Missing picture: {image_path.name}")

        paths.append(image_path)

    return paths




# ---- IDENTIFY A CAPTURE SET ----

# Fingerprint image contents so UI reruns do not stitch the same set repeatedly.
def get_set_id(image_paths):
    fingerprint = sha256()

    for image_path in image_paths:
        image_path = Path(image_path)
        fingerprint.update(image_path.name.encode("utf-8"))
        image_digest = sha256(image_path.read_bytes()).digest()
        fingerprint.update(image_digest)

    return fingerprint.hexdigest()




# ---- STITCH AND SAVE ----

# Save a spherical PNG and its measured viewing angles, including excluded filenames.
def stitch_images(image_paths, output_path, ratio_threshold=0.7):
    if isinstance(ratio_threshold, bool):
        raise ValueError("SIFT match ratio must be a number, not a boolean")
    if not isinstance(ratio_threshold, (int, float)):
        raise ValueError("SIFT match ratio must be a number")
    if not isfinite(ratio_threshold):
        raise ValueError("SIFT match ratio must be finite")
    if ratio_threshold < 0.1:
        raise ValueError("SIFT match ratio must be at least 0.1")
    if ratio_threshold > 0.95:
        raise ValueError("SIFT match ratio must be at most 0.95")

    image_paths = [Path(path) for path in image_paths]
    if len(image_paths) < 2:
        raise ValueError("Stitching needs at least two overlapping pictures")
    output_path = Path(output_path)
    if output_path.suffix.lower() != ".png":
        raise ValueError("Use a .png output filename for the panorama")
    if output_path.resolve() in [path.resolve() for path in image_paths]:
        raise ValueError("Panorama output must not replace an input picture")

    panorama, geometry, included, image_scale = stitch_spherical(image_paths, ratio_threshold)
    excluded = []
    for index, path in enumerate(image_paths):
        if index not in included:
            excluded.append(path.name)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        saved = cv2.imwrite(str(output_path), panorama)
    except cv2.error as error:
        raise OSError("Could not write the panorama image") from error
    if not saved:
        raise OSError("Could not write the panorama image")

    metadata = {
        "algorithm": ALGORITHM_VERSION,
        "projection": "equirectangular",
        "image_scale": float(image_scale),
        "ratio_threshold": ratio_threshold,
        "geometry": geometry,
        "excluded_images": excluded,
        "viewer_error": None,
    }
    output_path.with_suffix(".json").write_text(json.dumps(metadata, indent=2))
    return {"path": output_path, **metadata}




QUICK_LOOKUP = """
QUICK LOOKUP

INPUT
    get_picture_paths        -> Requires numbered pictures up to the set's saved target.
    get_set_id               -> Content hash used to avoid repeated work on UI reruns.

STITCHING
    stitch_spherical         -> SIFT, pairwise matching, camera refinement, spherical warp, blending.
    ratio_threshold          -> Lowe's ratio, default 0.7; higher accepts more ambiguous matches.
    ALGORITHM_VERSION        -> Invalidates previous algorithms' automatic attempt cache.
    spherical_stitching.py   -> Owns camera alignment, warping, seams, and angular geometry.

OUTPUT AND LIMITS
    stitch_images            -> Saves panorama.png and panorama.json, returns path and metadata.
    excluded_images          -> Pictures outside the selected connected group.
    geometry                 -> Actual image bounds: haov, vaov, vOffset for the interactive viewer.
    image_scale              -> Composition scale; reduced when output would exceed 16 megapixels.
    Missing coverage         -> White pixels and white viewer background, never invented scene content.
    Full 360                 -> Requires overlapping pictures around the whole circle.
    Alignment failure        -> Reported as an error; existing results remain until a successful stitch.
"""
