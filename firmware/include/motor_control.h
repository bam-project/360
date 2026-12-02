#pragma once

bool initializeMotors();
bool validMovement(int pulseMicroseconds, unsigned long durationMs);
bool startPanMove(int pulseMicroseconds, unsigned long durationMs);
bool startTiltMove(int pulseMicroseconds, unsigned long durationMs);
void stopMotors();
void updateMotors();
bool motorsBusy();
