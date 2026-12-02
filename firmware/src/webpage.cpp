#include "webpage.h"


// Registers API request callbacks supplied by main.cpp.
void setupWebpage(
    WebServer& server,
    void (*onCaptureRequest)(),
    void (*onStatusRequest)(),
    void (*onMoveRequest)(),
    void (*onStopRequest)()
)
{
    server.on("/capture", HTTP_GET, onCaptureRequest);
    server.on("/status", HTTP_GET, onStatusRequest);
    server.on("/move", HTTP_POST, onMoveRequest);
    server.on("/stop", HTTP_POST, onStopRequest);
    // Reply with 404 when no registered path and method match.
    server.onNotFound([&server]() { server.send(404, "text/plain", "Unknown route or method"); });

}

/*
QUICK LOOKUP

ROLE
    Registers HTTP API routes; does not include motor or camera headers.
    Decisions             -> Callback functions in main.cpp coordinate the hardware.

FUNCTION INPUTS
    server                -> Reference to the existing WebServer object, not a copy.
    void (*callback)()    -> Pointer to a function with no parameters and no return value.
    onCaptureRequest      -> main.cpp handler for requesting a JPEG.
    onStatusRequest       -> main.cpp handler for reading readiness and busy state.
    onMoveRequest         -> main.cpp handler for validating and starting a timed move.
    onStopRequest         -> main.cpp handler for commanding an early stop.
    setupWebpage          -> Registers routes; server.begin() is called separately in main.

ROUTES
    GET /capture          -> Invokes onCaptureRequest.
    GET /status           -> Invokes onStatusRequest.
    POST /move            -> Invokes onMoveRequest; form fields parsed by main.cpp.
    POST /stop            -> Invokes onStopRequest.
    Unmatched request     -> 404 with a plain-text response.

C++ AND HTTP NOTATION
    [&server]() { ... }   -> Anonymous function retaining a reference to the server.
    POST                  -> Used for commands; GET retrieves status or images.
*/
