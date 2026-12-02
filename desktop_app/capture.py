"""Save verified pictures and run the capture/movement sequence independently of the UI."""

import os
import threading
import time
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError

from PIL import Image

from esp32_client import (
    capture_image,
    get_status,
    move_motor,
    stop_motors,
    resolve_motor_axis,
)
from storage import (
    create_set,
    get_picture_count,
    validate_picture_count,
    validate_pan_passes,
    DEFAULT_PICTURE_COUNT,
    DEFAULT_PAN_PASSES,
)


RETRY_DELAY_SECONDS = 2
MOVEMENT_WAIT_SECONDS = 15

_job_lock = threading.Lock()
_latest_job = None


# ---- SAVE ONE PICTURE ----

# Decode, write, flush, and verify a JPEG before exposing its final numbered filename.
def save_picture(esp32_url, file_path):
    output_path = Path(file_path)
    if output_path.exists():
        raise FileExistsError(f"Picture already exists: {output_path.name}")

    image_bytes = capture_image(esp32_url)
    with Image.open(BytesIO(image_bytes)) as image:
        if image.format != "JPEG":
            raise ValueError("The downloaded picture is not a JPEG")
        image.load()  # Decode all pixels; rejects damaged or truncated image data.

    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with NamedTemporaryFile(dir=output_path.parent, suffix=".part", delete=False) as temporary_file:
            temporary_path = Path(temporary_file.name)
            temporary_file.write(image_bytes)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())

        if temporary_path.read_bytes() != image_bytes:
            raise OSError("Saved image does not match the downloaded bytes")

        # Same-directory hard link publishes the finished file atomically, without overwriting.
        os.link(temporary_path, output_path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    return output_path


# Find the first unused filename within this set’s saved picture target.
def next_picture_path(pictures_folder):
    folder = Path(pictures_folder)
    total_pictures = get_picture_count(folder)

    for picture_number in range(1, total_pictures + 1):
        picture_path = folder / f"{picture_number}.jpg"
        if not picture_path.exists():
            return picture_path
    return None




# ---- BACKGROUND CAPTURE JOB ----

class CaptureJob:
    # ---- SETTINGS FOR ONE RUN ----

    # Copy settings once so edits in Streamlit do not change a capture already in progress.
    def __init__(
        self,
        folder,
        address,
        pulse_us,
        duration_ms,
        swap_axes=False,
        picture_count=DEFAULT_PICTURE_COUNT,
        tilt_pulse_us=1550,
        tilt_duration_ms=250,
        pan_passes=DEFAULT_PAN_PASSES,
    ):
        self.folder = Path(folder)
        self.esp32_url = address

        self.pictures_per_pass = validate_picture_count(picture_count)
        self.pan_passes = validate_pan_passes(pan_passes)
        self.total_pictures = self.pictures_per_pass * self.pan_passes

        self.pan_pulse_us = pulse_us
        self.pan_duration_ms = duration_ms
        self.tilt_pulse_us = tilt_pulse_us
        self.tilt_duration_ms = tilt_duration_ms
        self.pan_axis = resolve_motor_axis("pan", swap_axes)
        self.tilt_axis = resolve_motor_axis("tilt", swap_axes)

        self.cancel = threading.Event()
        self.progress_lock = threading.Lock()
        self.progress = {
            "phase": "starting",
            "saved": 0,
            "picture": 1,
            "attempt": 0,
            "message": "Checking ESP32",
            "error": None,
            "stop_error": None,
            "picture_count": self.total_pictures,
            "pan_pass": 1,
            "pan_passes": self.pan_passes,
            "pictures_per_pass": self.pictures_per_pass,
        }
        self.thread = threading.Thread(target=self.run, daemon=True)


    # ---- PROGRESS AND STOP REQUESTS ----

    # Return a consistent copy of progress for Streamlit to display.
    def snapshot(self):
        with self.progress_lock:
            return self.progress.copy()

    # Update live progress in memory for Streamlit to display.
    def update(self, **changes):
        with self.progress_lock:
            self.progress.update(changes)

    # Request cancellation without blocking the UI on a network operation.
    def request_stop(self):
        self.cancel.set()


    # ---- MAIN CAPTURE SEQUENCE ----

    # Save each picture before moving; finish without moving after the final picture.
    def run(self):
        outcome = "stopped"
        error_message = None

        try:
            status = get_status(self.esp32_url)
            if not status["camera_ready"]:
                raise RuntimeError("Camera must be ready before starting")
            if not status["motors_ready"]:
                raise RuntimeError("Motors must be ready before starting")
            if status["busy"]:
                raise RuntimeError("Motors are already busy; wait before starting a new set")

            for picture_number in range(1, self.total_pictures + 1):
                current_pan_pass = (picture_number - 1) // self.pictures_per_pass + 1
                self.update(pan_pass=current_pan_pass)

                if not self.capture_position(picture_number):
                    break
                if self.cancel.is_set():
                    break
                if picture_number == self.total_pictures:
                    outcome = "complete"
                    break
                if not self.move_to_next_position(picture_number):
                    break

        except Exception as error:
            outcome = "failed"
            error_message = str(error)
            with self.progress_lock:
                self.progress["failed_phase"] = self.progress["phase"]
        finally:
            self.finish(outcome, error_message)


    # ---- CAPTURE AND RETRY ----

    # Retry the same picture until it is saved or cancelled, without moving the motors.
    def capture_position(self, picture_number):
        attempt_number = 0
        picture_path = self.folder / f"{picture_number}.jpg"

        while not self.cancel.is_set():
            attempt_number += 1
            self.update(
                phase="capturing",
                picture=picture_number,
                attempt=attempt_number,
                message=f"Taking picture {picture_number}",
                error=None,
            )
            try:
                save_picture(self.esp32_url, picture_path)
                self.update(
                    saved=picture_number,
                    message=f"Picture {picture_number} saved",
                    error=None,
                )
                return True
            except FileExistsError:
                # An existing file cannot be verified as belonging to this motor position.
                raise
            except (OSError, ValueError) as error:
                self.update(
                    phase="retrying",
                    error=str(error),
                    message=f"Retrying picture {picture_number}; no movement",
                )
                self.cancel.wait(RETRY_DELAY_SECONDS)

        return False


    # ---- MOVEMENT AND SETTLING ----

    # Pan within a sequence or tilt between sequences, then wait for the motors to settle.
    def move_to_next_position(self, saved_picture_number):
        pan_pass_finished = saved_picture_number % self.pictures_per_pass == 0

        if pan_pass_finished:
            axis = self.tilt_axis
            pulse_us = self.tilt_pulse_us
            duration_ms = self.tilt_duration_ms
            next_pan_pass = saved_picture_number // self.pictures_per_pass + 1
            message = f"Tilting before pan sequence {next_pan_pass}"
        else:
            axis = self.pan_axis
            pulse_us = self.pan_pulse_us
            duration_ms = self.pan_duration_ms
            message = f"Panning to picture {saved_picture_number + 1}"

        self.update(phase="moving", message=message, error=None)
        # A lost movement reply leaves the position uncertain; never resend the command.
        move_motor(self.esp32_url, axis, pulse_us, duration_ms)
        self.update(phase="settling", message="Waiting for movement and settling")
        return self.wait_until_idle()

    # Retry status checks within the deadline without repeating the motor command.
    def wait_until_idle(self):
        deadline = time.monotonic() + MOVEMENT_WAIT_SECONDS
        last_connection_error = None

        while not self.cancel.is_set():
            seconds_remaining = deadline - time.monotonic()
            if seconds_remaining <= 0:
                message = f"Could not confirm motors idle within {MOVEMENT_WAIT_SECONDS} seconds."
                if last_connection_error is not None:
                    message += f" Last connection error: {last_connection_error}"
                raise TimeoutError(message)

            try:
                status = get_status(self.esp32_url, timeout=min(5, seconds_remaining))
            except HTTPError:
                raise
            except OSError as error:
                last_connection_error = error
                self.update(
                    phase="settling",
                    error=str(error),
                    message="Retrying status check; no new movement",
                )
                seconds_remaining = max(0, deadline - time.monotonic())
                self.cancel.wait(min(RETRY_DELAY_SECONDS, seconds_remaining))
                continue

            if not status["motors_ready"]:
                raise RuntimeError("ESP32 motors became unavailable")
            if not status["camera_ready"]:
                raise RuntimeError("ESP32 camera became unavailable")

            self.update(error=None, message="Waiting for movement and settling")
            if not status["busy"]:
                return True

            seconds_remaining = max(0, deadline - time.monotonic())
            self.cancel.wait(min(0.2, seconds_remaining))

        return False


    # ---- FINISH OR STOP ----

    # Stop incomplete runs and update the final result shown in Streamlit.
    def finish(self, outcome, error_message):
        stop_error = None
        if outcome != "complete":
            try:
                stop_motors(self.esp32_url)
            except Exception as error:
                stop_error = str(error)

        if outcome == "complete":
            message = f"All {self.total_pictures} pictures saved"
        elif outcome == "stopped":
            message = "Capture stopped"
        else:
            message = "Capture stopped after an error"

        self.update(
            phase=outcome,
            message=message,
            error=error_message,
            stop_error=stop_error,
        )




# ---- JOB REGISTRY ----

# Retrieve the latest run so it survives ordinary Streamlit reruns/browser reconnects.
def get_capture_job():
    with _job_lock:
        return _latest_job


# Report whether an automatic job still owns the hardware in this Python process.
def capture_running():
    job = get_capture_job()
    if job is None:
        return False
    return job.thread.is_alive()


# Allocate a fresh numbered set and start one job; reject overlapping automatic runs.
def start_capture(
    pictures_folder,
    address,
    pulse_us,
    duration_ms,
    swap_axes=False,
    picture_count=DEFAULT_PICTURE_COUNT,
    tilt_pulse_us=1550,
    tilt_duration_ms=250,
    pan_passes=DEFAULT_PAN_PASSES,
):
    global _latest_job
    validate_picture_count(picture_count)
    validate_pan_passes(pan_passes)
    # Validate tilt settings one condition at a time.
    if type(tilt_pulse_us) is not int:
        raise ValueError("Tilt pulse must be a whole number")
    if tilt_pulse_us < 1400:
        raise ValueError("Tilt pulse must be at least 1400 µs")
    if tilt_pulse_us > 1600:
        raise ValueError("Tilt pulse must be at most 1600 µs")

    if type(tilt_duration_ms) is not int:
        raise ValueError("Tilt duration must be a whole number")
    if tilt_duration_ms < 1:
        raise ValueError("Tilt duration must be at least 1 ms")
    if tilt_duration_ms > 1000:
        raise ValueError("Tilt duration must be at most 1000 ms")

    # Validate pan settings before creating a folder or contacting the board.
    if type(pulse_us) is not int:
        raise ValueError("Pan pulse must be a whole number")
    if pulse_us < 1400:
        raise ValueError("Pan pulse must be at least 1400 µs")
    if pulse_us > 1600:
        raise ValueError("Pan pulse must be at most 1600 µs")

    if type(duration_ms) is not int:
        raise ValueError("Pan duration must be a whole number")
    if duration_ms < 1:
        raise ValueError("Pan duration must be at least 1 ms")
    if duration_ms > 1000:
        raise ValueError("Pan duration must be at most 1000 ms")

    with _job_lock:
        if _latest_job is not None:
            if _latest_job.thread.is_alive():
                raise RuntimeError("Automatic capture is already running")
        folder = create_set(pictures_folder, picture_count, pan_passes)
        job = CaptureJob(
            folder=folder,
            address=address,
            pulse_us=pulse_us,
            duration_ms=duration_ms,
            swap_axes=swap_axes,
            picture_count=picture_count,
            tilt_pulse_us=tilt_pulse_us,
            tilt_duration_ms=tilt_duration_ms,
            pan_passes=pan_passes,
        )
        _latest_job = job
        job.thread.start()
        return job


QUICK_LOOKUP = """
QUICK LOOKUP

PICTURE SAVING
    save_picture         -> Downloads, fully decodes, writes, and verifies one JPEG.
    image.load()         -> Decodes all image pixels to detect damaged image data.
    .part file           -> Temporary file; incomplete saves never become numbered JPEGs.
    flush / fsync        -> Push buffered writes to the operating system and storage.
    os.link              -> Publishes the finished file without overwriting an existing one.
    next_picture_path    -> First available numbered filename within the set target, or None.

AUTOMATIC SEQUENCE
    start_capture        -> Creates a fresh numbered folder and launches CaptureJob.
    CaptureJob           -> Background worker; performs no Streamlit UI operations.
    pan_axis             -> Firmware axis selected at run start using the swap_axes setting.
    capture_position     -> Retries the same numbered picture until saved or cancelled.
    run                  -> Selected number of pan sequences with one tilt between sequences.
    tilt_axis            -> Physical tilt mapped through the swap_axes wiring preference.
    tilt_duration_ms     -> Independent duration of each tilt step; all steps use the same pulse.
    wait_until_idle      -> Retries status connection errors within a 15-second window.
    Status retry         -> Read-only; never repeats the preceding motor command.
    failed_phase         -> Records the operation active when a sequence fails.
    pictures_per_pass    -> Selected number of pictures at each tilt position.
    picture_count input  -> Pictures per pan sequence when starting a job.
    total_pictures       -> Target across all pan sequences; stored as progress["picture_count"].
    pan_pulse_us         -> Pan speed/direction pulse, separate from the tilt pulse.
    pan_duration_ms      -> Duration of each pan movement.
    esp32_url            -> Board address used for this capture run.
    move_to_next_position -> Sends one pan or tilt command and waits for settling.
    finish               -> Records completion, or requests a stop after failure/cancellation.
    Movement order       -> Save, pan/tilt, wait until idle, then capture; no move after the last picture.
    Final position       -> Remains at the final pan/tilt position; no automatic return.
    RETRY_DELAY_SECONDS  -> Two seconds between failed picture attempts.

PROGRESS AND STOPPING
    progress             -> Dictionary of progress fields read by Streamlit through snapshot().
    progress_lock        -> Prevents simultaneous reads and changes to those fields.
    cancel               -> Event checked between operations and during retry waits.
    snapshot             -> Returns a copy of progress under the state lock.
    update               -> Updates live progress in memory; no progress log is written to disk.
    request_stop         -> Sets the cancellation event; does not block the UI.
    get_capture_job      -> Retrieves the latest job across ordinary UI reruns.
    capture_running      -> True while the job's background thread is alive.
    Stop delay           -> Current HTTP request must return or time out first.
    Movement failure     -> Abort and attempt stop; never retry an uncertain move.

LIMITS
    Calibration          -> Pulse/duration settings do not guarantee a full 360-degree turn.
    Job registry         -> One active job per Python process; coordination requires one app process per ESP32.
    Python restart       -> Does not resume motor movement; saved pictures remain on disk.
"""
