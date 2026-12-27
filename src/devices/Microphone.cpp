//
// Created by david on 26.12.2026.
//

#include "devices/Microphone.h"

void MicrophoneActions::updateMic()
{
    int value = analogRead(MIC);

    low = min(low, value);
    high = max(high, value);

    if (millis() - start >= 50)
    {
        level = high - low;

        low = 1023;
        high = 0;

        start = millis();
    }
}

int MicrophoneActions::getMicLevel() const
{
    return level;
}
