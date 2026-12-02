#include <Arduino.h>
#include "webpage.h"
#include "camera_control.h"
#include "motor_control.h"
#include "wifi_control.h"


WebServer server(80);

bool motorsReady = false;
bool cameraReady = false;




// ---- REQUEST VALIDATION ----

// Return true only for nonempty text containing decimal digits.
bool containsOnlyDigits(const String& text) {
    if (text.length() == 0) {
        return false;
    }

    for (unsigned int i = 0; i < text.length(); i++) {
        if (text[i] < '0' || text[i] > '9') {
            return false;
        }
    }

    return true;
}




// ---- MOTOR REQUEST HANDLERS ----

// Validate a POST /move request and ask the motor module to start a timed move.
void handleMoveRequest() {
    if (!wifiControlAvailable()) {
        server.send(409, "text/plain", "Connect to the camera hotspot before moving the motors");
        return;
    }
    if (!motorsReady) {
        server.send(503, "text/plain", "Motor control is unavailable");
        return;
    }

    if (!server.hasArg("axis") ||
        !server.hasArg("pulse_us") ||
        !server.hasArg("duration_ms")) {
        server.send(400, "text/plain", "Missing movement parameters");
        return;
    }

    String axis = server.arg("axis");
    String pulseText = server.arg("pulse_us");
    String durationText = server.arg("duration_ms");

    if (axis != "pan" && axis != "tilt") {
        server.send(400, "text/plain", "Axis must be pan or tilt");
        return;
    }

    if (!containsOnlyDigits(pulseText) ||
        !containsOnlyDigits(durationText) ||
        pulseText.length() > 4 ||
        durationText.length() > 4) {
        server.send(400, "text/plain", "Invalid numeric parameters");
        return;
    }

    int pulse = pulseText.toInt();
    unsigned long duration = durationText.toInt();

    // Initial test limits, not the servo's full operating range.
    if (!validMovement(pulse, duration)) {
        server.send(400, "text/plain", "Movement outside test limits");
        return;
    }

    bool started;

    if (axis == "pan") {
        started = startPanMove(pulse, duration);
    } else {
        started = startTiltMove(pulse, duration);
    }

    if (!started) {
        server.send(409, "text/plain", "Motors are busy");
        return;
    }

    server.send(202, "text/plain", "Movement started");
}

// Handle POST /stop by commanding a stop and allowing settling to finish.
void handleStopRequest() {
    if (!motorsReady) {
        server.send(503, "text/plain", "Motor control is unavailable");
        return;
    }
    stopMotors();
    server.send(200, "text/plain", "Stop commanded; poll /status for settling");
}




// ---- CAMERA REQUEST HANDLER ----

// Handle GET /capture by checking readiness, sending one JPEG, and releasing it.
void handleCaptureRequest() {
    if (!cameraReady) {
        server.send(503, "text/plain", "Camera is unavailable");
        return;
    }

    if (motorsBusy()) {
        server.send(409, "text/plain", "Motors are moving or settling");
        return;
    }

    camera_fb_t* frame = captureFrame();

    if (frame == nullptr) {
        server.send(500, "text/plain", "Capture failed");
        return;
    }

    server.sendHeader("Cache-Control", "no-store");
    server.send_P(
        200,
        "image/jpeg",
        reinterpret_cast<const char*>(frame->buf),
        frame->len
    );

    releaseFrame(frame);
}




// ---- WEB STATUS HANDLER ----

// Handle GET /status by returning camera readiness, motor readiness, and busy state.
void handleStatusRequest() {
    String response = "{";

    response += "\"camera_ready\":";
    response += (cameraReady ? "true" : "false");

    response += ",\"motors_ready\":";
    response += (motorsReady ? "true" : "false");

    response += ",\"busy\":";
    response += (motorsBusy() ? "true" : "false");

    response += "}";

    server.send(200, "application/json", response);
}




// ---- STARTUP AND MAIN LOOP ----

// Initialize hardware, start the camera hotspot, and register the web request callbacks.
void setup() {
    Serial.begin(115200);

    cameraReady = initializeCamera();

    if (!cameraReady) {
        Serial.println("Camera setup failed");
    }

    motorsReady = initializeMotors();

    if (!motorsReady) {
        Serial.println("Motor setup failed");
    }

    initializeWifi();

    setupWebpage(
        server,
        handleCaptureRequest,
        handleStatusRequest,
        handleMoveRequest,
        handleStopRequest
    );
    server.begin();


}

// Stop motors if all hotspot clients disconnect, then service incoming web requests.
void loop() {
  // Stop when no hotspot clients remain; timed stops remain independent of HTTP.
  if (!wifiControlAvailable()) stopMotors();
  server.handleClient();
}

/*
QUICK LOOKUP

ROLE
    main.cpp              -> Coordinates modules and decides whether requests are allowed.
    camera_control        -> Owns sensor configuration and image buffers.
    motor_control         -> Owns PWM, movement limits, timing, and settling.
    webpage               -> Owns route registration.
    wifi_control          -> Starts the camera hotspot and retains its password.

SETUP AND STATE
    server(80)            -> HTTP server listening on port 80.
    cameraReady           -> Camera initialization succeeded; not an image-quality check.
    motorsReady           -> PWM/timer initialization succeeded; not servo detection.
    setup()               -> Runs once; hardware failures remain visible through /status.
    loop()                -> Stop if no hotspot clients remain and service incoming requests.
    Direct hotspot       -> Motor control and image transfer work without another Wi-Fi network.

MOTOR REQUESTS
    POST /move            -> Form fields: axis=pan|tilt, pulse_us, duration_ms.
    containsOnlyDigits    -> Rejects empty, negative, or mixed numeric/text input.
    validMovement         -> Motor module checks shared pulse and duration limits.
    startPanMove/TiltMove -> Return whether a timed movement could be started.
    POST /stop            -> Sends stop pulses; /status stays busy during settling.

CAMERA AND WEB REQUESTS
    GET /status           -> {"camera_ready":true,"motors_ready":true,"busy":false}
    busy                  -> Moving OR settling; false alone does not mean hardware ready.
    GET /capture          -> JPEG response; rejected while motors are busy.
    frame                 -> Pointer to camera_fb_t: image buffer plus metadata.
    frame->buf / len      -> Image bytes / byte count sent to the client.
    releaseFrame          -> Returns memory to camera driver after sending, not after saving.
    Cache-Control         -> no-store asks clients not to cache the JPEG.

RESPONSES AND CONTROL FLOW
    200 / 202             -> Request succeeded / movement accepted but not finished.
    400 / 409             -> Invalid input / command conflicts with current state.
    500 / 503             -> Capture failed / required hardware unavailable.
    setupWebpage          -> Receives function pointers; server invokes them on requests.
    HTTP processing       -> Synchronous: one handler runs at a time.
    Motor deadline timer  -> Runs separately so HTTP blocking does not pause timed stopping.
    Image saving          -> Client responsibility; no save acknowledgment or retry buffer yet.
*/
