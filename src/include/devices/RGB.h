//
// Created by david on 26.12.2026.
//

#ifndef AI_ARDUINO_RGB_H
#define AI_ARDUINO_RGB_H
#include <Arduino.h>

constexpr byte RED = 5, GREEN = 6, BLUE = 9;

class RGBActions {
public:
    void setColor(byte red, byte green, byte blue) {
        analogWrite(RED, red);
        analogWrite(GREEN, green);
        analogWrite(BLUE, blue);
    }
};


#endif //AI_ARDUINO_RGB_H