//
// Created by david on 26.12.2026.
//
#include "devices/Button.h"


byte ButtonActions::update() {
    if (first.pressed()) return first.pin;
    if (second.pressed()) return second.pin;

    return 0;
}