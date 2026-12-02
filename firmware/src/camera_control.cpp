#include "camera_control.h"
#include "esp_camera.h"
#include <Arduino.h>
#include "esp_timer.h"

// Configure board wiring, JPEG settings, and PSRAM; return initialization success.
bool initializeCamera() {
    camera_config_t config = {};

    config.pin_pwdn = -1;
    config.pin_reset = -1;

    config.pin_xclk = 15;
    config.pin_sccb_sda = 4;
    config.pin_sccb_scl = 5;

    config.pin_d0 = 11;  // CAM_Y2
    config.pin_d1 = 9;   // CAM_Y3
    config.pin_d2 = 8;   // CAM_Y4
    config.pin_d3 = 10;  // CAM_Y5
    config.pin_d4 = 12;  // CAM_Y6
    config.pin_d5 = 18;  // CAM_Y7
    config.pin_d6 = 17;  // CAM_Y8
    config.pin_d7 = 16;  // CAM_Y9

    config.pin_vsync = 6;  // CAM_VSYNC
    config.pin_href = 7;   // CAM_HREF
    config.pin_pclk = 13;  // CAM_PCLK

    config.xclk_freq_hz = 20000000;
    config.ledc_timer = LEDC_TIMER_0;
    config.ledc_channel = LEDC_CHANNEL_0;

    config.pixel_format = PIXFORMAT_JPEG;
    config.frame_size = FRAMESIZE_QXGA;  // 2048 × 1536
    config.jpeg_quality = 12;

    config.fb_location = CAMERA_FB_IN_PSRAM;
    config.fb_count = 1;
    config.grab_mode = CAMERA_GRAB_WHEN_EMPTY;

    int result = esp_camera_init(&config);

    if (result != ESP_OK) {
        Serial.printf("Camera initialization failed: 0x%x\n", result);
        return false;
    }

    Serial.println("Camera initialized");
    return true;
}

// Return a JPEG received after this request, or nullptr on failure; caller releases it.
camera_fb_t* captureFrame() {
    // Reject queued frames using the driver's first-DMA timestamp since boot.
    // This timestamps frame reception, not the sensor's exposure start.
    const int64_t requestedAt = esp_timer_get_time();
    while (esp_timer_get_time() - requestedAt < 3000000) {
        camera_fb_t* frame = esp_camera_fb_get();
        if (!frame) return nullptr;
        const int64_t capturedAt = int64_t(frame->timestamp.tv_sec) * 1000000 +
                                   frame->timestamp.tv_usec;
        if (capturedAt >= requestedAt && frame->format == PIXFORMAT_JPEG && frame->len) {
            return frame;
        }
        esp_camera_fb_return(frame);
    }
    return nullptr;
}

// Return a non-null image buffer to the camera driver for reuse.
void releaseFrame(camera_fb_t* frame) {
    if (frame != nullptr) {
        esp_camera_fb_return(frame);
    }
}

/*
QUICK LOOKUP

ROLE
    Camera driver only: no HTTP, motor commands, or sequence decisions.

CONFIGURATION
    camera_config_t       -> Struct containing wiring and image settings.
    config = {}           -> Zero-initializes fields before explicit assignments.
    pin_pwdn / pin_reset  -> -1 means no dedicated GPIO is assigned.
    XCLK / SCCB           -> GPIO15 clock; GPIO4 data and GPIO5 clock configure sensor.
    d0..d7                -> GPIO11,9,8,10,12,18,17,16 carry parallel image data.
    VSYNC / HREF / PCLK   -> GPIO6/7/13 supply frame, row, and data timing.
    LEDC timer/channel 0  -> Generate 20 MHz camera clock; separate from servo timer.
    PIXFORMAT_JPEG        -> Compressed image format suitable for HTTP transfer.
    FRAMESIZE_QXGA        -> 2048 x 1536 pixels.
    jpeg_quality = 12     -> Lower values mean higher JPEG quality / generally larger files.
    fb_count = 1          -> One frame buffer, allocated in external PSRAM.
    WHEN_EMPTY            -> Driver fills an available buffer; old frames can remain queued.

FUNCTION INPUT AND OUTPUT
    initializeCamera()    -> bool: true on success, false on initialization error.
    ESP_OK                -> Success status, equal to zero.
    captureFrame()        -> camera_fb_t pointer, or nullptr if no suitable frame is obtained.
    requestedAt           -> Request time in microseconds since boot.
    capturedAt            -> First DMA buffer timestamp; reception time, not exposure start.
    timestamp check       -> Discards queued frames older than the request.
    3000000               -> Three-second retry window checked BETWEEN driver calls.
                             A blocking driver call may extend total capture duration.
    releaseFrame(frame)   -> Returns buffer to driver; nullptr is ignored.

BUFFER OWNERSHIP
    frame->buf / len      -> JPEG data pointer / number of bytes.
    frame->width / height -> Dimensions in pixels.
    Caller                -> Must release each returned frame once after using it.
    After release         -> Pointer is no longer valid for caller access; driver may reuse its memory.
    Persistence           -> PSRAM is temporary; this module does not save image files.
*/
