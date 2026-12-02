#pragma once

#include <WebServer.h>

void setupWebpage(
    WebServer& server,
    void (*onCaptureRequest)(),
    void (*onStatusRequest)(),
    void (*onMoveRequest)(),
    void (*onStopRequest)()
);
