"""Streamlit interface: coordinate modules without mixing their implementations."""

from datetime import datetime
from pathlib import Path
from urllib.error import URLError

import streamlit as st

from capture import next_picture_path, save_picture, start_capture, get_capture_job, capture_running
from esp32_client import get_status, make_url, move_motor, stop_motors, resolve_motor_axis
from stitching import ALGORITHM_VERSION, get_picture_paths, get_set_id, stitch_images
from storage import create_set, list_pictures, list_sets, load_settings, read_json, write_json, get_picture_count, MIN_PICTURE_COUNT, MAX_PICTURE_COUNT, MAX_TILT_STEPS
from viewer import show_panorama


# ---- APP SETTINGS ----

SOFTWARE_FOLDER = Path(__file__).resolve().parent
PICTURES_FOLDER = SOFTWARE_FOLDER / "pictures"
SETTINGS_PATH = SOFTWARE_FOLDER / "settings.json"

st.set_page_config(page_title="360", page_icon="◉", layout="wide")

# Round image previews and embedded panorama frames throughout the gallery.
st.html("""
<style>
[data-testid="stImage"] img {
    border-radius: 14px;
}
iframe[title="Interactive stitched panorama"] {
    border-radius: 14px;
    overflow: hidden;
}
</style>
""")


# ---- SHARED ACTIONS ----

# Check device status only when the user clicks; never move hardware on a rerun.
def check_connection(address):
    try:
        status = get_status(address)
        st.session_state["device_status"] = status
        st.session_state["status_address"] = address
        st.session_state["status_time"] = datetime.now().strftime("%H:%M:%S")
        st.success("ESP32 connected")
    except (URLError, OSError, ValueError) as error:
        st.session_state.pop("device_status", None)
        st.error(f"Could not connect: {error}")


# Attempt stitching once per saved content hash, unless the user explicitly retries.
def stitch_set(folder, retry=False):
    try:
        ratio = load_settings(SETTINGS_PATH)["sift_ratio"]
        paths = get_picture_paths(folder)
        fingerprint = get_set_id(paths)
        state_path = folder / "stitch_state.json"
        state = read_json(state_path)

        already_attempted = state.get("attempted_set") == fingerprint
        if state.get("ratio_threshold") != ratio:
            already_attempted = False
        if state.get("algorithm") != ALGORITHM_VERSION:
            already_attempted = False
        if retry:
            already_attempted = False

        if already_attempted:
            return

        state = {"attempted_set": fingerprint, "ratio_threshold": ratio, "algorithm": ALGORITHM_VERSION,
                 "error": None, "running": True}
        write_json(state_path, state)

        try:
            with st.spinner(f"Stitching set {folder.name}..."):
                stitch_images(paths, folder / "panorama.png", ratio_threshold=ratio)
        except (OSError, ValueError, RuntimeError) as error:
            state["error"] = str(error)

        state["running"] = False
        write_json(state_path, state)

        if state["error"]:
            st.error(state["error"])
        else:
            st.success(f"Panorama for set {folder.name} is saved")

    except (OSError, ValueError) as error:
        st.error(f"Could not prepare the set: {error}")


# Create a new capture folder and make it the Home tab's active set.
def new_capture_set(picture_count, tilt_steps):
    try:
        folder = create_set(PICTURES_FOLDER, picture_count, pan_passes=tilt_steps + 1)
        st.session_state["active_set"] = folder.name
        st.rerun()
    except OSError as error:
        st.error(f"Could not create a set: {error}")




# ---- SETTINGS TAB ----

# Edit persistent connection/viewer preferences and expose explicit manual motor commands.
def render_settings(settings):
    st.subheader("Settings")

    with st.form("preferences"):
        left, right = st.columns(2, gap="large")
        with left:
            st.markdown("#### ESP32 connection")
            address = st.text_input("ESP32 address", value=settings["esp32_url"])
            st.markdown("#### Capture settings")
            picture_count = st.number_input("Pictures per pan sequence", MIN_PICTURE_COUNT, MAX_PICTURE_COUNT,
                                            int(settings["picture_count"]), step=1,
                                            help="Pictures at each tilt position. Applies to new sets.")
            tilt_steps = st.number_input("Tilt steps", 0, MAX_TILT_STEPS, int(settings["tilt_steps"]), step=1,
                                         help="0 captures one pan sequence. Each tilt adds another sequence.")
            st.markdown("#### Motor movement")
            swap_axes = st.checkbox("Swap pan and tilt", value=settings["swap_axes"])
            pan = st.number_input("Pan pulse (µs)", 1400, 1600, int(settings["pan_pulse"]), step=5)
            tilt = st.number_input("Tilt pulse (µs)", 1400, 1600, int(settings["tilt_pulse"]), step=5)
            duration = st.number_input("Pan duration (ms)", 1, 1000, int(settings["move_duration"]), step=10)
            tilt_duration = st.number_input("Tilt duration (ms)", 1, 1000, int(settings["tilt_duration"]), step=10)
        with right:
            st.markdown("#### Panorama viewer")
            minimum = st.number_input("Minimum field of view (°)", 10, 120, int(settings["min_zoom"]))
            initial = st.number_input("Default field of view (°)", 10, 120, int(settings["start_zoom"]))
            maximum = st.number_input("Maximum field of view (°)", 10, 120, int(settings["max_zoom"]))
            height = st.number_input("Viewer height (px)", 300, 900, int(settings["viewer_height"]), step=20)
            scroll = st.checkbox("Allow scroll-wheel zoom", value=settings["scroll_zoom"])
        st.markdown("#### Stitching")
        ratio = st.number_input("SIFT match ratio", 0.1, 0.95,
                                float(settings["sift_ratio"]), step=0.05, format="%.2f",
                                help="Default: 0.70. Higher values accept more matches, but can reduce alignment accuracy.")
        saved = st.form_submit_button("Save settings", type="primary")

    if saved:
        try:
            make_url(address, "/status")
            if not minimum <= initial:
                raise ValueError("Minimum must be ≤ default ≤ maximum field of view")
            if not initial <= maximum:
                raise ValueError("Minimum must be ≤ default ≤ maximum field of view")
            settings = {
                "esp32_url": address.strip().rstrip("/"),
                "min_zoom": minimum, "start_zoom": initial, "max_zoom": maximum,
                "viewer_height": height, "scroll_zoom": scroll,
                "pan_pulse": pan, "tilt_pulse": tilt, "move_duration": duration,
                "swap_axes": swap_axes,
                "sift_ratio": ratio,
                "picture_count": picture_count,
                "tilt_duration": tilt_duration,
                "tilt_steps": tilt_steps,
            }
            write_json(SETTINGS_PATH, settings)
            st.success("Settings saved")
        except (OSError, ValueError) as error:
            st.error(str(error))

    st.divider()
    st.markdown("#### Test the connection and motors")
    check, pan_button, tilt_button, stop_button = st.columns(4)
    if check.button("Check connection", key="settings_connection", width="stretch"):
        check_connection(settings["esp32_url"])

    command = None
    if pan_button.button("Test pan", disabled=capture_running(), width="stretch"):
        command = "pan"
    if tilt_button.button("Test tilt", disabled=capture_running(), width="stretch"):
        command = "tilt"
    try:
        if command:
            axis = resolve_motor_axis(command, settings["swap_axes"])
            if command == "tilt":
                duration_ms = settings["tilt_duration"]
            else:
                duration_ms = settings["move_duration"]
            reply = move_motor(
                settings["esp32_url"],
                axis,
                settings[f"{command}_pulse"],
                duration_ms,
            )
            st.info(reply)
        if stop_button.button("Stop motors", key="settings_stop", width="stretch"):
            job = get_capture_job()
            if capture_running():
                job.request_stop()
                st.info("Capture cancellation requested")
            else:
                st.info(stop_motors(settings["esp32_url"]))
    except (URLError, OSError, ValueError) as error:
        st.error(f"Motor request failed: {error}")

    return settings




# ---- AUTOMATIC CAPTURE PROGRESS ----

# Poll background progress without blocking the Stop button during slow downloads.
@st.fragment(run_every=1)
def render_capture_progress():
    job = get_capture_job()
    if job is None:
        return

    progress = job.snapshot()
    target = progress["picture_count"]
    st.progress(progress["saved"] / target, text=f"Set {job.folder.name} · {progress['saved']}/{target} saved")
    st.caption(f"Pan sequence {progress['pan_pass']} of {progress['pan_passes']}")
    st.write(progress["message"])
    if progress["phase"] in ("capturing", "retrying"):
        st.caption(f"Picture {progress['picture']} · attempt {progress['attempt']}")
    if progress["error"]:
        st.warning(progress["error"])
    if progress["stop_error"]:
        st.error("Stop could not be confirmed: " + progress["stop_error"])

    if job.thread.is_alive():
        if st.button("Stop capture", key="auto_stop", type="primary"):
            job.request_stop()
        if job.cancel.is_set():
            st.info("Stopping after the current request returns. No further movement will start.")
        return

    # Stitch only when all requested verified saves completed; persist attempt guards on disk.
    if st.session_state.get("capture_finished_folder") != str(job.folder):
        st.session_state["capture_finished_folder"] = str(job.folder)
        if progress["phase"] == "complete":
            stitch_set(job.folder)
        st.rerun()




# ---- HOME TAB ----

# Show one-click capture, device status, and manual capture tools.
def render_home(settings):
    folders = list_sets(PICTURES_FOLDER)
    left, right = st.columns([3, 2], gap="large")

    with left:
        st.subheader("Capture")
        pan_passes = settings["tilt_steps"] + 1
        st.caption(f"{pan_passes} pan sequences × {settings['picture_count']} pictures · "
                   f"{pan_passes * settings['picture_count']} pictures total · {settings['tilt_steps']} tilt steps")
        if st.button("Start automatic capture", disabled=capture_running(), type="primary", width="stretch"):
            try:
                job = start_capture(PICTURES_FOLDER, settings["esp32_url"],
                                    settings["pan_pulse"], settings["move_duration"],
                                    swap_axes=settings["swap_axes"], picture_count=settings["picture_count"],
                                    tilt_pulse_us=settings["tilt_pulse"],
                                    tilt_duration_ms=settings["tilt_duration"], pan_passes=pan_passes)
                st.session_state["active_set"] = job.folder.name
                st.rerun()
            except (OSError, ValueError, RuntimeError) as error:
                st.error(f"Could not start capture: {error}")
        render_capture_progress()

    with right:
        with st.container(border=True):
            st.markdown("**Device**")
            st.caption(settings["esp32_url"])
            status = st.session_state.get("device_status")
            if st.session_state.get("status_address") != settings["esp32_url"]:
                status = None
            if status:
                if status["camera_ready"]:
                    st.write("Camera: ready")
                else:
                    st.write("Camera: unavailable")

                if status["motors_ready"]:
                    st.write("Motors: ready")
                else:
                    st.write("Motors: unavailable")

                if status["busy"]:
                    st.write("Activity: moving / settling")
                else:
                    st.write("Activity: idle")
                st.caption("Last checked " + st.session_state["status_time"])
            else:
                st.caption("Connection not checked")
            if st.button("Refresh status", width="stretch"):
                check_connection(settings["esp32_url"])

    st.divider()
    header, create = st.columns([4, 1])
    header.subheader("Current capture set")
    if create.button("New set", disabled=capture_running(), width="stretch"):
        new_capture_set(settings["picture_count"], settings["tilt_steps"])

    if not folders:
        st.info("Create a set to begin.")
        return

    names = [folder.name for folder in folders]
    if st.session_state.get("active_set") not in names:
        st.session_state["active_set"] = names[-1]
    name = st.selectbox("Capture into", names, key="active_set", disabled=capture_running(), format_func=lambda value: f"Set {value}")
    folder = PICTURES_FOLDER / name
    pictures = list_pictures(folder)
    target = get_picture_count(folder)
    st.progress(min(len(pictures) / target, 1.0), text=f"{len(pictures)} of {target} pictures saved")
    next_path = next_picture_path(folder)

    capture_column, stitch_column = st.columns(2)
    capture_disabled = capture_running()
    if next_path is None:
        capture_disabled = True

    if capture_column.button(
        "Capture one picture", disabled=capture_disabled, width="stretch"
    ):
        try:
            with st.spinner("Capturing and saving..."):
                save_picture(settings["esp32_url"], next_path)
            if next_picture_path(folder) is None:
                stitch_set(folder)
            st.rerun()
        except (URLError, OSError, ValueError) as error:
            st.error(f"Could not capture: {error}")

    stitching_disabled = capture_running()
    if next_path is not None:
        stitching_disabled = True

    if stitch_column.button(
        "Stitch / retry this set", disabled=stitching_disabled, width="stretch"
    ):
        stitch_set(folder, retry=True)

    state = read_json(folder / "stitch_state.json")
    if state.get("error"):
        st.warning("Last stitching attempt: " + state["error"])
    elif state.get("running"):
        st.warning("A stitching attempt was interrupted. Use Stitch / retry this set.")

    if next_path is None:
        st.success("Set complete. Explore it in Pictures or Panoramas, or create a new set.")
    if pictures:
        st.image(str(pictures[-1]), caption=f"Latest picture · {name}/{pictures[-1].name}", width=500)




# ---- PICTURES TAB ----

# Browse numbered folders and thumbnails without triggering capture or stitching.
def render_pictures():
    st.subheader("Picture library")
    folders = list_sets(PICTURES_FOLDER)
    if not folders:
        st.info("No picture sets yet.")
        return

    browser, gallery = st.columns([1, 4], gap="large")
    with browser:
        st.markdown("**Folders**")
        folder_labels = {
            folder.name: f"📁 {folder.name} · {len(list_pictures(folder))}/{get_picture_count(folder)}"
            for folder in folders
        }
        name = st.radio("Capture sets", [folder.name for folder in folders],
                        format_func=lambda value: folder_labels[value],
                        label_visibility="collapsed")
    with gallery:
        folder = PICTURES_FOLDER / name
        pictures = list_pictures(folder)
        st.markdown(f"#### Set {name}")
        if not pictures:
            st.info("No pictures yet.")
        for start in range(0, len(pictures), 3):
            columns = st.columns(3)
            for column, path in zip(columns, pictures[start:start + 3]):
                with column:
                    with st.container(border=True):
                        st.image(str(path), caption=path.name)
                        st.download_button("Download", path.read_bytes(), file_name=path.name,
                                           mime="image/jpeg", key=f"download_{name}_{path.name}")




# ---- PANORAMAS TAB ----

# Show all saved panoramas, then open the selected result in the interactive viewer.
def render_panoramas(settings):
    st.subheader("Panorama library")
    paths = []
    for folder in list_sets(PICTURES_FOLDER):
        panorama_path = folder / "panorama.png"
        if panorama_path.is_file():
            paths.append(panorama_path)
    if not paths:
        st.info("No panoramas yet.")
        return

    labels = [f"Panorama {path.parent.name}" for path in paths]
    browser, gallery = st.columns([1, 4], gap="large")

    with browser:
        st.markdown("**Folders**")
        selected = st.radio(
            "Panorama sets",
            range(len(paths)),
            format_func=lambda value: "📁 " + labels[value],
            label_visibility="collapsed",
            key="panorama_folder",
        )

    with gallery:
        path = paths[selected]
        st.markdown(f"#### {labels[selected]}")
        st.caption(f"Pictures → Set {path.parent.name}")

        with st.container(border=True, width=420):
            st.image(str(path), caption=labels[selected], width=380)
            download_name = labels[selected].lower().replace(" ", "_") + ".png"
            st.download_button("Download panorama", path.read_bytes(),
                               file_name=download_name, mime="image/png")

        metadata = read_json(path.with_suffix(".json"))
        excluded = metadata.get("excluded_images", [])
        if excluded:
            st.warning("Partial result · excluded pictures: " + ", ".join(excluded))

        st.markdown("**Interactive view**")
        if metadata.get("viewer_error"):
            st.info(metadata["viewer_error"])
        else:
            with st.container(width=900):
                show_panorama(path, metadata.get("geometry"), preferences=settings)





# ---- PAGE LAYOUT ----

st.title("360")

try:
    preferences = load_settings(SETTINGS_PATH)
    home_tab, settings_tab, pictures_tab, panoramas_tab = st.tabs(["Home", "Settings", "Pictures", "Panoramas"])

    # Render Settings first so saved preferences apply to every tab on the same rerun.
    with settings_tab:
        preferences = render_settings(preferences)
    with home_tab:
        render_home(preferences)
    with pictures_tab:
        render_pictures()
    with panoramas_tab:
        render_panoramas(preferences)
except (OSError, ValueError) as error:
    st.error(f"Could not load the library or settings: {error}")


# QUICK LOOKUP
#     Home            -> Status, active set, manual capture, stitching, new folders.
#     Settings        -> Persistent address, picture count, zoom, height, and motor defaults.
#     Pictures        -> Numbered folder browser, thumbnails, individual downloads.
#     Panoramas       -> Saved results from all sets, downloads, interactive viewer.
#     Hardware calls  -> Explicit UI actions and the active automatic capture job.
#     Automatic Start -> Configured pan sequences separated by tilt steps, verified saving, then stitching.
#     stitch_set      -> Coordinates stitching; records attempts to prevent unwanted repeats.
#     storage.py      -> Owns folder allocation and JSON persistence.
