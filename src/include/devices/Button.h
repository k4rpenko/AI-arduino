//
// Created by david on 26.12.2026.
//

#ifndef AI_ARDUINO_BUTTON_H
#define AI_ARDUINO_BUTTON_H
#include <Arduino.h>

constexpr byte BUTTON_1 = 2, BUTTON_2 = 4;

struct Button {
    byte pin;
    bool last = HIGH, stable = HIGH;
    unsigned long changedAt = 0;

    explicit Button(byte number) : pin(number) {}

    bool pressed() {
        bool value = digitalRead(pin);
        if (value != last) {
            last = value;
            changedAt = millis();
        }
        if (value == stable || millis() - changedAt < 25) return false;
        stable = value;
        return stable == LOW;
    }
};

class ButtonActions {
private:
    Button& first;
    Button& second;

public:
    ButtonActions(Button& b1, Button& b2) : first(b1), second(b2) {}

    byte update();
};


#endif //AI_ARDUINO_BUTTON_H
