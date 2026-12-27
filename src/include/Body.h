//
// Created by david on 26.12.2026.
//

#ifndef AI_ARDUINO_COMMANDS_H
#define AI_ARDUINO_COMMANDS_H


#include "devices/Button.h"
#include "devices/Buzzer.h"
#include "devices/Display.h"
#include "devices/Microphone.h"
#include "devices/RGB.h"
#include <ArduinoJson.h>

#include <Arduino.h>

struct Body {
    bool active = true;

    byte red = 0;
    byte green = 0;
    byte blue = 0;

    bool speaking = false;
    int soundLevel = 0;

    unsigned long lastInteraction = 0;

    char top[17] = "";
    char bottom[17] = "";
};

class BodyActions {
private:
    Body state;

public:
    const Body& getState() const;
    void sendState();


    void setup();

    void powerButton(bool& actions);

    void setRGB(byte red, byte green, byte blue);
    void setLCD(const char* top, const char* bottom);
    void setBUZZER(unsigned int hz, unsigned long duration);
    void microphone();

};


#endif //AI_ARDUINO_COMMANDS_H