//
// Created by david on 26.12.2026.
//

#ifndef AI_ARDUINO_MICROPHONE_H
#define AI_ARDUINO_MICROPHONE_H
#include <Arduino.h>

constexpr byte MIC = A0;

class MicrophoneActions
{
private:
    int low = 1023;
    int high = 0;
    int level = 0;

    unsigned long start = 0;

public:
    void updateMic();
    int getMicLevel() const;
};

#endif //AI_ARDUINO_MICROPHONE_H
