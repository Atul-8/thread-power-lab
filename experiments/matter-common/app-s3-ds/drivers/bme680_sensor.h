// BME680 temperature/humidity source for the esp-matter sensors example.
// Runs ESPHome's BME680 driver (vendored under drivers/esphome_bme680/) on the same legacy
// I2C driver the example already uses (GPIO9/10, address 0x76), so the Matter path reports the
// real on-board sensor instead of the bring-up stub.
//
// Datasheet: https://www.bosch-sensortec.com/products/environmental-sensors/gas-sensors/bme680/

#pragma once

#include <esp_err.h>
#include <cstdint>

using bme680_sensor_cb_t = void (*)(uint16_t endpoint_id, float value, void *user_data);

typedef struct {
    struct {
        bme680_sensor_cb_t cb = nullptr;
        uint16_t endpoint_id = 0;
    } temperature;

    struct {
        bme680_sensor_cb_t cb = nullptr;
        uint16_t endpoint_id = 0;
    } humidity;

    void *user_data = nullptr;

    uint32_t interval_ms = 120000;

    int i2c_sda = 9;
    int i2c_scl = 10;
    uint8_t i2c_address = 0x76;
    uint32_t i2c_frequency_hz = 100000;

    uint16_t heater_temperature_c = 320;
    uint16_t heater_duration_ms = 150;
} bme680_sensor_config_t;

esp_err_t bme680_sensor_init(bme680_sensor_config_t *config);
