"""Send requests to the ESP32. The UI and image saving live in other files."""

import json
from http.client import IncompleteRead
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen


# ---- SETTINGS ----

REQUEST_TIMEOUT = 5
CAPTURE_TIMEOUT = 30



# ---- ADDRESS HELPER ----

# Clean the base address and add the requested route.
def make_url(esp32_url, route):
    address = esp32_url.strip()
    address = address.rstrip("/")
    parts = urlsplit(address)

    if parts.scheme not in ("http", "https"):
        raise ValueError("Start the ESP32 address with http:// or https://")

    if not parts.hostname:
        raise ValueError("Enter the ESP32 IP address or hostname")

    if parts.path:
        raise ValueError("Enter only the base address, without /status or another route")

    if parts.query:
        raise ValueError("The ESP32 address must not contain query parameters")

    if parts.fragment:
        raise ValueError("The ESP32 address must not contain a # fragment")

    return address + route




# ---- GET: READ STATUS ----

# Read the readiness and busy flags from the ESP32.
def get_status(esp32_url, timeout=REQUEST_TIMEOUT):
    url = make_url(esp32_url, "/status")

    with urlopen(url, timeout=timeout) as response:
        status = json.load(response)

    if not isinstance(status, dict):
        raise ValueError("Expected a status dictionary from the ESP32")

    required_flags = ["camera_ready", "motors_ready", "busy"]

    for flag in required_flags:
        value = status.get(flag)

        if not isinstance(value, bool):
            raise ValueError(f"Missing or invalid status flag: {flag}")

    return status




# ---- GET: CAPTURE IMAGE ----

# Download one JPEG and return its bytes without saving a file.
def capture_image(esp32_url, timeout=CAPTURE_TIMEOUT):
    url = make_url(esp32_url, "/capture")
    request = Request(url, method="GET")
    request.add_header("Cache-Control", "no-cache")

    with urlopen(request, timeout=timeout) as response:
        if response.headers.get_content_type() != "image/jpeg":
            raise ValueError("The ESP32 did not return a JPEG image")

        try:
            image_bytes = response.read()
        except IncompleteRead as error:
            received_bytes = len(error.partial)
            expected_bytes = response.headers.get("Content-Length", "unknown")
            raise ValueError(
                f"Incomplete JPEG: received {received_bytes} of {expected_bytes} bytes"
            ) from error

    # JPEG files begin and end with these marker bytes.
    has_start = image_bytes.startswith(b"\xff\xd8")
    has_end = image_bytes.endswith(b"\xff\xd9")

    if not has_start:
        raise ValueError("The JPEG is empty or missing its start marker")

    if not has_end:
        raise ValueError("The JPEG is incomplete: its end marker is missing")

    return image_bytes




# ---- POST: SHARED REQUEST HELPER ----

# Send form fields to a route and return the ESP32's text reply.
def send_post(esp32_url, route, fields, timeout=REQUEST_TIMEOUT):
    url = make_url(esp32_url, route)

    # Example: {"axis": "pan"} becomes the text "axis=pan", then bytes.
    form_text = urlencode(fields)
    form_bytes = form_text.encode("utf-8")

    request = Request(url, data=form_bytes, method="POST")
    request.add_header("Content-Type", "application/x-www-form-urlencoded")

    with urlopen(request, timeout=timeout) as response:
        reply_bytes = response.read()

    return reply_bytes.decode("utf-8")




# ---- POST: MOVE A MOTOR ----

# Maps the physical axis to the firmware command for the selected wiring arrangement.
def resolve_motor_axis(axis, swap_axes=False):
    if axis not in ("pan", "tilt"):
        raise ValueError("Choose 'pan' or 'tilt'")
    if not swap_axes:
        return axis
    if axis == "pan":
        return "tilt"
    return "pan"


# Request one timed movement; the reply means accepted, not finished.
def move_motor(esp32_url, axis, pulse_us, duration_ms, timeout=REQUEST_TIMEOUT):
    if axis not in ("pan", "tilt"):
        raise ValueError("Choose 'pan' or 'tilt'")

    # Exact int checks also reject True and False, which Python treats as integers.
    if type(pulse_us) is not int:
        raise ValueError("Pulse width must be a whole integer")

    if type(duration_ms) is not int:
        raise ValueError("Movement duration must be a whole integer")

    # Provisional movement limits match the firmware and require coordinated calibration.
    if pulse_us < 1400:
        raise ValueError("Pulse width must be at least 1400 microseconds")

    if pulse_us > 1600:
        raise ValueError("Pulse width must be at most 1600 microseconds")

    if duration_ms < 1:
        raise ValueError("Duration must be at least 1 millisecond")

    if duration_ms > 1000:
        raise ValueError("Duration must be at most 1000 milliseconds")

    fields = {
        "axis": axis,
        "pulse_us": pulse_us,
        "duration_ms": duration_ms,
    }

    return send_post(esp32_url, "/move", fields, timeout)




# ---- POST: STOP MOTORS ----

# Requests a stop; subsequent status responses indicate whether settling has finished.
def stop_motors(esp32_url, timeout=REQUEST_TIMEOUT):
    fields = {}
    return send_post(esp32_url, "/stop", fields, timeout)




QUICK_LOOKUP = """
QUICK LOOKUP


MAIN FUNCTIONS
    get_status(url)                   -> Returns a dictionary of readiness/busy flags.
    capture_image(url)                -> Returns JPEG bytes; does not save them.
    move_motor(url, axis, us, ms)      -> Starts pan or tilt; returns a text reply.
    stop_motors(url)                  -> Commands a stop; returns a text reply.

HELPERS
    resolve_motor_axis               -> Swaps pan/tilt commands when the wiring setting is enabled.
    make_url                         -> Cleans the address and appends a route.
    send_post                        -> Sends form fields shared by move and stop.
    urlencode                        -> Converts a dictionary into HTTP form text.
    encode / decode                  -> Text to bytes / bytes to text.
    with urlopen(...)                -> Opens a response and closes it after use.

ERRORS AND TIMING
    ValueError                       -> Invalid input or unexpected response data.
    HTTPError                        -> ESP32 rejected a request, such as busy (409).
    URLError / OSError               -> Connection or network problem.
    Exceptions                       -> Pass back to the caller for UI/error handling.
    timeout                          -> Socket wait limit, not a total operation deadline.
    Automatic retries                -> None; repeating a move could move the motor twice.
    Timed-out movement               -> Outcome is uncertain; status reports readiness and busy state, not position.
    IncompleteRead                   -> Converted to ValueError so capture.py can retry the picture.
    JPEG marker checks               -> Basic completeness check, not full image decoding.
"""
