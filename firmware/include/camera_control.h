#pragma once

#include "esp_camera.h"

bool initializeCamera();
camera_fb_t* captureFrame();
void releaseFrame(camera_fb_t* frame);