#include "motor_control.h"

#include <Arduino.h>
#include "driver/ledc.h"
#include "esp_timer.h"
#include "freertos/semphr.h"

namespace {
    // ---- PINS AND PWM SETTINGS ----

    const int PAN_SERVO_PIN = 21;
    const int TILT_SERVO_PIN = 47;
    const int PAN_STOP_US = 1500;
    const int TILT_STOP_US = 1500;
    const int SERVO_FREQUENCY_HZ = 50;
    const int SERVO_RESOLUTION_BITS = 14;

    // Servo channels share timer 1; the camera uses timer 0.
    const ledc_mode_t SERVO_MODE = LEDC_LOW_SPEED_MODE;
    const ledc_timer_t SERVO_TIMER = LEDC_TIMER_1;
    const ledc_channel_t PAN_LEDC_CHANNEL = LEDC_CHANNEL_2;
    const ledc_channel_t TILT_LEDC_CHANNEL = LEDC_CHANNEL_3;

    // Provisional software limits, not calibrated mechanical limits.
    const int MIN_PULSE_US = 1400;
    const int MAX_PULSE_US = 1600;
    const unsigned long MAX_MOVE_MS = 1000;
    const unsigned long SETTLING_TIME_MS = 500;
    const unsigned long MOTOR_CHECK_INTERVAL_US = 1000;


    // ---- MOVEMENT STATE ----

    bool ready = false;
    bool motorMoving = false;
    bool motorSettling = false;
    unsigned long movementStartedMs = 0;
    unsigned long movementDurationMs = 0;
    unsigned long settlingStartedMs = 0;
    SemaphoreHandle_t motorMutex = nullptr;
    esp_timer_handle_t motorTimer = nullptr;


    // ---- PWM HELPERS ----

    // Convert the HIGH pulse duration into the PWM driver's duty count.
    int pulseToDuty(int pulseMicroseconds) {
        const int dutySteps = 1 << SERVO_RESOLUTION_BITS;
        const int periodMicroseconds = 1000000 / SERVO_FREQUENCY_HZ;
        return pulseMicroseconds * dutySteps / periodMicroseconds;
    }

    // Write one channel's pulse and report whether the driver accepted it.
    bool writePulse(ledc_channel_t channel, int pulseMicroseconds) {
        esp_err_t result = ledc_set_duty(SERVO_MODE, channel, pulseToDuty(pulseMicroseconds));

        if (result == ESP_OK) {
            result = ledc_update_duty(SERVO_MODE, channel);
        }
        if (result != ESP_OK) {
            Serial.printf("Motor PWM write failed: %s\n", esp_err_to_name(result));
        }
        return result == ESP_OK;
    }

    // Configure the PWM frequency and resolution shared by both servos.
    bool configurePwmTimer() {
        ledc_timer_config_t config = {};
        config.speed_mode = SERVO_MODE;
        config.duty_resolution = static_cast<ledc_timer_bit_t>(SERVO_RESOLUTION_BITS);
        config.timer_num = SERVO_TIMER;
        config.freq_hz = SERVO_FREQUENCY_HZ;
        config.clk_cfg = LEDC_AUTO_CLK;

        esp_err_t result = ledc_timer_config(&config);
        if (result != ESP_OK) {
            Serial.printf("Motor PWM timer setup failed: %s\n", esp_err_to_name(result));
        }
        return result == ESP_OK;
    }

    // Connect one GPIO to a PWM channel, initially sending its stop pulse.
    bool configureChannel(int pin, ledc_channel_t channel, int stopPulse) {
        ledc_channel_config_t config = {};
        config.gpio_num = pin;
        config.speed_mode = SERVO_MODE;
        config.channel = channel;
        config.intr_type = LEDC_INTR_DISABLE;
        config.timer_sel = SERVO_TIMER;
        config.duty = pulseToDuty(stopPulse);

        esp_err_t result = ledc_channel_config(&config);
        if (result != ESP_OK) {
            Serial.printf("Motor channel setup failed: %s\n", esp_err_to_name(result));
        }
        return result == ESP_OK;
    }


    // ---- INDEPENDENT TIMING AND SETUP CLEANUP ----

    // Run movement checks on the ESP timer task while HTTP requests may block loop().
    void checkMotorDeadline(void*) {
        updateMotors();
    }

    // Start a periodic callback that checks movement deadlines every millisecond.
    bool configureMovementTimer() {
        esp_timer_create_args_t config = {};
        config.callback = checkMotorDeadline;
        config.name = "motor_deadline";

        if (esp_timer_create(&config, &motorTimer) != ESP_OK) {
            return false;
        }
        return esp_timer_start_periodic(motorTimer, MOTOR_CHECK_INTERVAL_US) == ESP_OK;
    }

    // Release partially configured resources when motor initialization fails.
    void releaseMotorSetup(bool panConfigured, bool tiltConfigured) {
        if (motorTimer != nullptr) {
            esp_timer_delete(motorTimer);
            motorTimer = nullptr;
        }
        if (panConfigured) {
            ledc_stop(SERVO_MODE, PAN_LEDC_CHANNEL, 0);
        }
        if (tiltConfigured) {
            ledc_stop(SERVO_MODE, TILT_LEDC_CHANNEL, 0);
        }
        ledc_timer_pause(SERVO_MODE, SERVO_TIMER);
        vSemaphoreDelete(motorMutex);
        motorMutex = nullptr;
    }


    // ---- MOVEMENT HELPERS ----

    // Send both stop pulses and begin settling; the caller must hold motorMutex.
    bool stopLocked() {
        bool panStopped = writePulse(PAN_LEDC_CHANNEL, PAN_STOP_US);
        bool tiltStopped = writePulse(TILT_LEDC_CHANNEL, TILT_STOP_US);

        if (motorMoving) {
            motorMoving = false;
            motorSettling = true;
            settlingStartedMs = millis();
        }
        return panStopped && tiltStopped;
    }

    // Start one timed axis movement if the inputs are valid and both motors are idle.
    bool startMove(ledc_channel_t channel, int pulseMicroseconds, unsigned long durationMs) {
        if (!ready || !validMovement(pulseMicroseconds, durationMs)) {
            return false;
        }

        xSemaphoreTake(motorMutex, portMAX_DELAY);
        if (motorMoving || motorSettling) {
            xSemaphoreGive(motorMutex);
            return false;
        }
        if (!stopLocked()) {
            xSemaphoreGive(motorMutex);
            return false;
        }

        movementDurationMs = durationMs;
        movementStartedMs = millis();
        motorMoving = true;

        bool pulseWritten = writePulse(channel, pulseMicroseconds);
        if (!pulseWritten) {
            stopLocked();
        }
        xSemaphoreGive(motorMutex);
        return pulseWritten;
    }
}




// ---- INITIALIZATION ----

// Configure both PWM outputs and independent deadline checks; return setup success.
bool initializeMotors() {
    if (ready) {
        return true;
    }

    motorMutex = xSemaphoreCreateMutex();
    if (motorMutex == nullptr) {
        return false;
    }
    if (!configurePwmTimer()) {
        vSemaphoreDelete(motorMutex);
        motorMutex = nullptr;
        return false;
    }

    bool panConfigured = configureChannel(PAN_SERVO_PIN, PAN_LEDC_CHANNEL, PAN_STOP_US);
    bool tiltConfigured = configureChannel(TILT_SERVO_PIN, TILT_LEDC_CHANNEL, TILT_STOP_US);
    if (!panConfigured || !tiltConfigured || !configureMovementTimer()) {
        releaseMotorSetup(panConfigured, tiltConfigured);
        Serial.println("Motor PWM setup failed");
        return false;
    }

    ready = true;
    Serial.println("Motor PWM initialized");
    return true;
}




// ---- MOVEMENT COMMANDS ----

// Check pulse width and duration against the provisional software limits.
bool validMovement(int pulseMicroseconds, unsigned long durationMs) {
    bool pulseAllowed = pulseMicroseconds >= MIN_PULSE_US && pulseMicroseconds <= MAX_PULSE_US;
    bool durationAllowed = durationMs >= 1 && durationMs <= MAX_MOVE_MS;
    return pulseAllowed && durationAllowed;
}

// Request a timed pan movement and report whether it was accepted.
bool startPanMove(int pulseMicroseconds, unsigned long durationMs) {
    return startMove(PAN_LEDC_CHANNEL, pulseMicroseconds, durationMs);
}

// Request a timed tilt movement and report whether it was accepted.
bool startTiltMove(int pulseMicroseconds, unsigned long durationMs) {
    return startMove(TILT_LEDC_CHANNEL, pulseMicroseconds, durationMs);
}

// Stop both motors without restarting an existing settling period.
void stopMotors() {
    if (!ready) {
        return;
    }
    xSemaphoreTake(motorMutex, portMAX_DELAY);
    stopLocked();
    xSemaphoreGive(motorMutex);
}




// ---- STATUS AND TIMING ----

// Report whether a movement or the settling pause is still underway.
bool motorsBusy() {
    if (!ready) {
        return false;
    }
    xSemaphoreTake(motorMutex, portMAX_DELAY);
    bool busy = motorMoving || motorSettling;
    xSemaphoreGive(motorMutex);
    return busy;
}

// Stop expired movements and finish settling while holding the state lock.
void updateMotors() {
    if (motorMutex == nullptr) {
        return;
    }
    xSemaphoreTake(motorMutex, portMAX_DELAY);
    if (motorMoving && millis() - movementStartedMs >= movementDurationMs) {
        stopLocked();
    }
    if (motorSettling && millis() - settlingStartedMs >= SETTLING_TIME_MS) {
        motorSettling = false;
    }
    xSemaphoreGive(motorMutex);
}

/*
QUICK LOOKUP

ROLE AND PRIVATE HELPERS
    namespace { ... }     -> Keeps implementation details private to this source file.
    pulseToDuty           -> pulse_us * 16384 / 20000 at the current settings.
    writePulse            -> Writes duty to an ESP-IDF LEDC channel and reports errors.
    configurePwmTimer     -> Sets the shared servo PWM frequency and resolution.
    configureMovementTimer -> Starts independent movement deadline checks.
    releaseMotorSetup     -> Releases partially initialized resources after setup failure.
    configureChannel      -> Binds a GPIO and channel to the explicit servo timer.
    startMove             -> Shared implementation behind pan and tilt entry points.
    stopLocked            -> Internal stop operation; requires the caller to hold the mutex.

PINS AND SIGNALS
    PAN / TILT GPIO       -> 21 / 47.
    STOP_US               -> 1500 us per servo initially; physical calibration still required.
    50 Hz                 -> One pulse every 20 ms; HIGH duration controls speed/direction.
    14-bit resolution     -> 16384 duty steps per period, about 1.22 us per step.
    Channels 2 / 3        -> Explicitly share LEDC timer 1; camera uses timer 0.
    Continuous rotation   -> Pulse width commands speed/direction, not a target angle.

COMMANDS AND LIMITS
    initializeMotors      -> Initializes outputs at stop pulses and starts timing service.
    ready                 -> Initialization succeeded, not proof of physical servo connection.
    validMovement         -> 1400..1600 us and 1..1000 ms; provisional test limits.
    startPanMove/TiltMove -> bool accepted; reject if unready, invalid, moving, or settling.
    stopMotors            -> Stop either axis; an active move transitions into settling.
    motorsBusy            -> True during movement OR settling.
    SETTLING_TIME_MS      -> 500 ms initial pause after stopping; requires physical testing.

TIMING AND SHARED STATE
    millis()              -> Milliseconds since startup; elapsed subtraction handles rollover.
    movementStartedMs     -> Start timestamp for the active movement.
    movementDurationMs    -> Requested movement duration, not a target angle.
    settlingStartedMs     -> Timestamp of actual stop command.
    motorTimer            -> ESP timer invokes updateMotors approximately every 1000 us.
    Timer task            -> Deadline checks continue when synchronous HTTP blocks loop().
    motorMutex            -> Allows only one task to read/change motor state at a time.
    xSemaphoreTake/Give   -> Acquire/release that lock; prevents concurrent state changes.
    Timing precision      -> Task scheduling still adds jitter; not a hard real-time guarantee.
    Repeat stop           -> Does not restart an already active settling period.
*/
