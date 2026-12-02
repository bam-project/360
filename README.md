# 360

I built this to understand how to capture and stitch a 360° panorama using an ESP32 camera and a 3D-printed pan/tilt rig.

C++ firmware handles the hardware. A Python app handles capture, stitching, and viewing. They communicate over HTTP through the ESP32 hotspot.

## Features

- Automatic capture with adjustable picture count, tilt steps, and motor timing.
- Retries failed captures and waits for the picture to save before moving.
- SIFT feature matching and spherical panorama stitching.
- Interactive panorama viewer with zoom controls.

## Hardware

- FORIOT ESP32-S3 CAM N16R8: 16 MB flash and 8 MB PSRAM.
- OV3660 camera sensor.
- Two TD-8135MG continuous-rotation servos for pan and tilt.
- Printed PLA frame.

Parts and the [assembly tutorial](mechanical/assembly-tutorial.html) are in `mechanical/`. Print the horn fit test first.

## Getting started

Build and upload `firmware/` with PlatformIO. Hotspot credentials are in [wifi_control.cpp](firmware/src/wifi_control.cpp).

Run the desktop app from the project root (macOS or Linux):

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r desktop_app/requirements.txt
python -m streamlit run desktop_app/main.py
```

Connect to the ESP32 hotspot (`http://192.168.4.1`). Motor and capture settings are in **Settings**; start a sequence from **Home**.

Output: `desktop_app/pictures/<set number>/` contains the JPEGs, `panorama.png`, and JSON metadata.

## Tools used

| Tool | Used for |
| --- | --- |
| [PlatformIO](https://platformio.org/) / [Arduino ESP32](https://github.com/espressif/arduino-esp32) | Building and uploading the firmware. |
| [ESP32 Camera](https://github.com/espressif/esp32-camera) | Camera setup and JPEG capture. |
| [Streamlit](https://streamlit.io/) | Interface and controls. |
| [OpenCV](https://opencv.org/) | Feature matching, alignment, and stitching. |
| [NumPy](https://numpy.org/) | Image arrays and calculations. |
| [Pillow](https://python-pillow.org/) | Checking and displaying pictures. |
| [Pannellum](https://pannellum.org/) | Interactive panorama viewing. |

## Credits

- **Viewer:** Pannellum 2.5.6 by Matthew Petroff and contributors. Its license and notice are included in `desktop_app/vendor/`.
- **AI help:** [ChatGPT](https://chatgpt.com/) helped with development, documentation, and the assembly tutorial.

## Notes

Motor positioning is time-based, with no angle feedback.

Stitching can exclude pictures that don't align. I kept partial results visible to see what worked.

The panorama viewer works offline; the assembly tutorial loads its libraries online.
