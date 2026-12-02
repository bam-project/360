#include "wifi_control.h"

#include <Arduino.h>
#include <WiFi.h>

namespace {
    // Change these values to set the hotspot name and password.
    // The password must contain 8 to 63 characters.
    const char HOTSPOT_NAME[] = "moon";
    const char HOTSPOT_PASSWORD[] = "12345678moon";

    bool hotspotReady = false;
}


// Start the camera hotspot and print its connection details over USB Serial.
void initializeWifi() {
    WiFi.persistent(false);
    WiFi.mode(WIFI_AP);

    hotspotReady = WiFi.softAP(HOTSPOT_NAME, HOTSPOT_PASSWORD);
    if (!hotspotReady) {
        Serial.println("Could not start the camera hotspot");
        return;
    }

    Serial.print("Setup Wi-Fi: ");
    Serial.println(HOTSPOT_NAME);
    Serial.print("Setup password: ");
    Serial.println(HOTSPOT_PASSWORD);
    Serial.println("ESP32 address: http://" + WiFi.softAPIP().toString());
}


// Allow movement only while at least one device is connected to the camera hotspot.
bool wifiControlAvailable() {
    return hotspotReady && WiFi.softAPgetStationNum() > 0;
}

/*
QUICK LOOKUP

SETTINGS
    HOTSPOT_NAME         -> Hotspot name; edit the constant above and upload the firmware.
    HOTSPOT_PASSWORD     -> Hotspot password; 8 to 63 characters, set in this source file.

FUNCTIONS
    initializeWifi       -> Starts the hotspot and prints its connection details.
    wifiControlAvailable -> True while the hotspot is running and a device is connected.
    hotspotReady         -> Records whether starting the hotspot succeeded.
    WIFI_AP              -> Access-point-only mode; the board does not join another network.
*/
