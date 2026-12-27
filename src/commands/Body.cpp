//
// Created by david on 26.12.2026.
//
#include <Body.h>

Button first(BUTTON_1), second(BUTTON_2);
ButtonActions buttonActions(first, second);
RGBActions rgb;
BuzzerActions buzzer;
MicrophoneActions mic;

void BodyActions::setup()
{
    Serial.begin(115200);

    pinMode(BUTTON_1, INPUT_PULLUP);
    pinMode(BUTTON_2, INPUT_PULLUP);
    pinMode(BUZZER, OUTPUT);
    rgb.setColor(0, 0, 0);
    lcd.init();
    lcd.backlight();
    lcd.print("Ready");
}


void BodyActions::powerButton(bool& actions) {
    byte button = buttonActions.update();

    if (button == BUTTON_1) {
        actions = !actions;
        if (!actions)
        {
            rgb.setColor(250, 0, 0);
        }
        else
        {
            rgb.setColor(0, 0, 0);
        }
    }
    // else if (button == BUTTON_2) {
    //
    // }
}


void BodyActions::setRGB(byte red, byte green, byte blue)
{
    rgb.setColor(red, green, blue);
    Serial.println("OK");

    state.red = red;
    state.green = green;
    state.blue = blue;
}

void BodyActions::setLCD(const char* top, const char* bottom) {
    lcd.clear();

    lcd.setCursor(0, 0);
    lcd.print(top);

    lcd.setCursor(0, 1);
    lcd.print(bottom);

    lcd.backlight();

    Serial.println("OK");
}

void BodyActions::setBUZZER(unsigned int hz, unsigned long duration)
{
    buzzer.beep(hz, duration);
    Serial.println("OK");
}

void BodyActions::microphone()
{
    mic.updateMic();
    state.soundLevel = mic.getMicLevel();
}

void BodyActions::sendState()
{
    StaticJsonDocument<256> doc;

    doc["active"] = state.active;
    doc["uptime"] = millis();
    doc["soundLevel"] = state.soundLevel;
    doc["speaking"] = state.speaking;
    doc["lastInteraction"] = state.lastInteraction;

    JsonArray rgb = doc.createNestedArray("rgb");

    rgb.add(state.red);
    rgb.add(state.green);
    rgb.add(state.blue);

    doc["top"] = state.top;
    doc["bottom"] = state.bottom;

    serializeJson(doc, Serial);
    Serial.println();
}
