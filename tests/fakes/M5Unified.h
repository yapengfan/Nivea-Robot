#pragma once

#include <stddef.h>
#include <stdint.h>

struct FakeI2C {
    uint8_t regs[256] = {};
    unsigned reads = 0, writes = 0;
    bool offline = false;

    bool readRegister(uint8_t addr, uint8_t reg, uint8_t* data, size_t n, uint32_t hz);
    bool writeRegister8(uint8_t addr, uint8_t reg, uint8_t value, uint32_t hz);
};

struct FakeM5 { FakeI2C In_I2C; };
extern FakeM5 M5;
