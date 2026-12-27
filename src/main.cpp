#include <Arduino.h>
#include <Wire.h>
#include <LiquidCrystal_I2C.h>

#include <Body.h>

BodyActions commands;

bool actions = true;

void setup()
{
    commands.setup();
}

void loop() {

    commands.powerButton(actions);

    if (actions) {
        commands.microphone();
    }

    if (Serial.available() > 0 && actions) {
        String message = Serial.readStringUntil('\n');

        StaticJsonDocument<256> doc;

        DeserializationError error = deserializeJson(doc, message);


        if (error) {
            Serial.println("ERR Invalid JSON");
        }
        else {
            const char* device = doc["device"] | "";

            if (strcmp(device, "rgb") == 0) {
                commands.setRGB(
                    doc["red"],
                    doc["green"],
                    doc["blue"]
                );
            }
            else if (strcmp(device, "lcd") == 0) {
                commands.setLCD(
                    doc["top"] | "",
                    doc["bottom"] | ""
                );
            }
            else if (strcmp(device, "buzzer") == 0) {
                commands.setBUZZER(
                    doc["hz"],
                    doc["duration"]
                );
            }
            else if (strcmp(device, "state") == 0) {
                commands.sendState();
            }
            else if (strcmp(device, "stop") == 0) {
                noTone(BUZZER);
                Serial.println("OK");
            }
            else
            {
                Serial.println("ERR Unknown device");
            }
        }
    }
}
