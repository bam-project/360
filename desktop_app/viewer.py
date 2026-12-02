"""Embed an interactive panorama without stretching partial coverage to 360 degrees."""

import base64
import json
from math import isfinite
from pathlib import Path

import streamlit as st


# ---- ZOOM SETTINGS ----

# Field of view in degrees: smaller values zoom in; larger values zoom out.
MIN_VIEW_DEGREES = 50
START_VIEW_DEGREES = 55
MAX_VIEW_DEGREES = 100
VIEWER_ASSETS = Path(__file__).resolve().parent / "vendor" / "pannellum-2.5.6"




# ---- BUILD THE INTERACTIVE PAGE ----

# Package the local PNG and its angular coverage into a Pannellum page.
def make_viewer_html(panorama_path, geometry, preferences=None):
    if not preferences:
        preferences = {}
    minimum = float(preferences.get("min_zoom", MIN_VIEW_DEGREES))
    initial = float(preferences.get("start_zoom", START_VIEW_DEGREES))
    maximum = float(preferences.get("max_zoom", MAX_VIEW_DEGREES))
    height = int(preferences.get("viewer_height", 360))
    for field_of_view in (minimum, initial, maximum):
        if not isfinite(field_of_view):
            raise ValueError("Field of view must be finite")

    if minimum < 10:
        raise ValueError("Minimum field of view must be at least 10 degrees")
    if initial < minimum:
        raise ValueError("Default field of view must be at least the minimum")
    if initial > maximum:
        raise ValueError("Default field of view must not exceed the maximum")
    if maximum > 120:
        raise ValueError("Maximum field of view must be at most 120 degrees")

    if height < 300:
        raise ValueError("Viewer height must be at least 300 pixels")
    if height > 900:
        raise ValueError("Viewer height must be at most 900 pixels")

    horizontal = float(geometry["haov"])
    vertical = float(geometry["vaov"])
    offset = float(geometry["vOffset"])

    for angle in (horizontal, vertical, offset):
        if not isfinite(angle):
            raise ValueError("Viewer angles must be finite numbers")

    if horizontal <= 0:
        raise ValueError("Horizontal coverage must be positive")
    if horizontal > 360:
        raise ValueError("Horizontal coverage cannot exceed 360 degrees")
    if vertical <= 0:
        raise ValueError("Vertical coverage must be positive")
    if vertical > 180:
        raise ValueError("Vertical coverage cannot exceed 180 degrees")
    if abs(offset) + vertical / 2 > 90.5:
        raise ValueError("Vertical coverage extends beyond the sphere")

    image_bytes = Path(panorama_path).read_bytes()
    image_text = base64.b64encode(image_bytes).decode("ascii")
    image_url = "data:image/png;base64," + image_text

    settings = {
        "type": "equirectangular",
        "panorama": image_url,
        "autoLoad": True,
        "haov": horizontal,
        "vaov": vertical,
        "vOffset": offset,
        "pitch": offset,
        "yaw": 0,
        "hfov": initial,
        "minHfov": minimum,
        "maxHfov": maximum,
        "minYaw": -180,
        "maxYaw": 180,
        "minPitch": -90,
        "maxPitch": 90,
        "backgroundColor": [1, 1, 1],
        # Allow white surroundings instead of forcing zoom to hide missing coverage.
        "avoidShowingBackground": False,
        "mouseZoom": bool(preferences.get("scroll_zoom", False)),
        "keyboardZoom": False,
        "touchPanSpeedCoeffFactor": 1,
        "showZoomCtrl": True,
        "showFullscreenCtrl": True,
    }

    # Only serialized JSON settings are inserted; filenames and user text are not executable HTML.
    configuration = json.dumps(settings, allow_nan=False)
    stylesheet = (VIEWER_ASSETS / "pannellum.css").read_text(encoding="utf-8")
    javascript = (VIEWER_ASSETS / "pannellum.js").read_text(encoding="utf-8")
    return """<!DOCTYPE html>
<html>
<head>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>VIEWER_STYLESHEET</style>
<style>
html,body{margin:0;height:100%;overflow:hidden;}
#panorama{height:520px;width:100%;border-radius:14px;overflow:hidden;}
#loading{position:absolute;top:12px;left:12px;z-index:10;
background:white;color:#222;padding:8px;font:14px sans-serif;}
</style>
</head>
<body>
<div id="panorama"></div>
<div id="loading" role="status">Loading interactive viewer...</div>
<script>VIEWER_JAVASCRIPT</script>
<script>
if (typeof pannellum === 'undefined') {
    document.getElementById('loading').textContent =
        'Viewer could not start. The flat preview is still available.';
} else {
    const viewer = pannellum.viewer('panorama', CONFIGURATION);
    viewer.on('load', function () {
        document.getElementById('loading').style.display = 'none';
    });
    viewer.on('error', function (message) {
        const loading = document.getElementById('loading');
        loading.style.display = 'block';
        loading.textContent = 'Viewer error: ' + message;
    });
}
</script>
</body>
</html>""".replace("CONFIGURATION", configuration).replace("height:520px", f"height:{height}px").replace(
        "VIEWER_STYLESHEET", stylesheet
    ).replace("VIEWER_JAVASCRIPT", javascript)




# ---- SHOW IN STREAMLIT ----

# Display a draggable panorama using verified coverage, or explain missing metadata.
def show_panorama(panorama_path, geometry=None, preferences=None):
    if geometry is None:
        metadata_path = Path(panorama_path).with_suffix(".json")
        if metadata_path.is_file():
            metadata = json.loads(metadata_path.read_text())
            geometry = metadata.get("geometry")

    if geometry is None:
        st.info("Click Retry stitching to generate viewer geometry. Flat preview remains available.")
        return

    st.caption("Drag to look around. Use + / − to zoom. Adjust the viewing range in Settings.")
    try:
        html = make_viewer_html(panorama_path, geometry, preferences)
    except (OSError, ValueError, KeyError) as error:
        st.warning(f"Interactive view unavailable: {error}")
        return

    height = 360
    if preferences:
        height = preferences.get("viewer_height", 360)
    st.iframe(html, height=height, alt="Interactive stitched panorama")




QUICK_LOOKUP = """
QUICK LOOKUP

FUNCTIONS
    make_viewer_html      -> Packages the local PNG and viewer settings into HTML.
    show_panorama        -> Displays that HTML in a Streamlit iframe.
    preferences          -> Saved UI settings passed by main.py.

PANORAMA GEOMETRY
    haov / vaov          -> Horizontal / vertical span of the image in degrees.
    vOffset              -> Vertical center relative to the estimated horizon.
    Coverage             -> Taken from stitching geometry; partial images remain partial.
    Uncaptured regions   -> Current spherical output fills gaps with white; older images keep their pixels.

VIEW CONTROLS
    hfov                 -> Current horizontal field of view; smaller means closer zoom.
    minHfov / maxHfov    -> Zoom bounds from Settings, default 50..100 degrees.
    Initial view         -> Defaults to 55 degrees; saved Settings can override it.
    Viewer height        -> Defaults to 360 pixels; adjustable in Settings.
    mouseZoom            -> Scroll-wheel zoom; off by default, adjustable in Settings.
    Background           -> White outside captured coverage; no forced background-hiding zoom.
    load event           -> Hides the temporary loading label when the image is ready.

DISPLAY
    Base64               -> Embeds image bytes without separate image hosting.
    Pannellum            -> JavaScript panorama viewer with dragging and zoom buttons.
    VIEWER_ASSETS        -> Bundled Pannellum 2.5.6 JavaScript, CSS, and license.
    Offline viewing      -> Library, control icons, and panorama are embedded in the iframe.
    st.iframe            -> Embeds the interactive HTML inside Streamlit.
"""
