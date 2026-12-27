//
// Created by david on 26.12.2026.
//

#ifndef AI_ARDUINO_BUZZER_H
#define AI_ARDUINO_BUZZER_H
#include <Arduino.h>

constexpr byte BUZZER = 8;

class BuzzerActions
{
    public:

    void beep(unsigned int frequency, unsigned long durationMs) {
        tone(BUZZER, frequency, durationMs);
    }
};

#endif //AI_ARDUINO_BUZZER_H
