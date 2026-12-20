// Implementation of the ESPHome compatibility layer for the vendored BME680 driver.
// I2C goes through the ESP-IDF legacy driver (same bus the rest of the example uses); the
// deferred read after the measurement window uses esp_timer.
#include "esphome_shim.h"

#include <driver/i2c.h>
#include <esp_log.h>
#include <esp_rom_sys.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>

#include <vector>

namespace esphome {
namespace shim {

void log(int level, const char *tag, const char *format, ...)
{
    va_list args;
    va_start(args, format);
    esp_log_writev(static_cast<esp_log_level_t>(level), tag, format, args);
    va_end(args);
}

}  // namespace shim

uint32_t millis()
{
    return static_cast<uint32_t>(esp_timer_get_time() / 1000);
}

void delay(uint32_t ms)
{
    esp_rom_delay_us(ms * 1000);
}

namespace i2c {

// Provided by the driver adapter: which IDF port/GPIOs the shared bus lives on.
i2c_port_t shim_i2c_port();
uint32_t shim_i2c_frequency_hz();

static bool i2c_write(uint8_t address, const uint8_t *data, size_t len)
{
    i2c_cmd_handle_t cmd = i2c_cmd_link_create();
    i2c_master_start(cmd);
    i2c_master_write_byte(cmd, (address << 1) | I2C_MASTER_WRITE, true);
    i2c_master_write(cmd, const_cast<uint8_t *>(data), len, true);
    i2c_master_stop(cmd);
    const esp_err_t err = i2c_master_cmd_begin(shim_i2c_port(), cmd, pdMS_TO_TICKS(100));
    i2c_cmd_link_delete(cmd);
    return err == ESP_OK;
}

static bool i2c_read(uint8_t address, const uint8_t *write_data, size_t write_len, uint8_t *read_data,
                     size_t read_len)
{
    i2c_cmd_handle_t cmd = i2c_cmd_link_create();
    i2c_master_start(cmd);
    i2c_master_write_byte(cmd, (address << 1) | I2C_MASTER_WRITE, true);
    if (write_len > 0) {
        i2c_master_write(cmd, const_cast<uint8_t *>(write_data), write_len, true);
    }
    i2c_master_start(cmd);
    i2c_master_write_byte(cmd, (address << 1) | I2C_MASTER_READ, true);
    if (read_len > 1) {
        i2c_master_read(cmd, read_data, read_len - 1, I2C_MASTER_ACK);
    }
    i2c_master_read_byte(cmd, read_data + read_len - 1, I2C_MASTER_NACK);
    i2c_master_stop(cmd);
    const esp_err_t err = i2c_master_cmd_begin(shim_i2c_port(), cmd, pdMS_TO_TICKS(100));
    i2c_cmd_link_delete(cmd);
    return err == ESP_OK;
}

bool I2CDevice::read_byte(uint8_t reg, uint8_t *value)
{
    return this->status_comm_result(i2c_read(this->address_, &reg, 1, value, 1));
}

bool I2CDevice::read_bytes(uint8_t reg, uint8_t *data, size_t len)
{
    return this->status_comm_result(i2c_read(this->address_, &reg, 1, data, len));
}

bool I2CDevice::write_byte(uint8_t reg, uint8_t value)
{
    const uint8_t payload[2] = {reg, value};
    return this->status_comm_result(i2c_write(this->address_, payload, 2));
}

bool I2CDevice::write_byte_16(uint8_t reg, uint16_t value)
{
    const uint8_t payload[3] = {reg, static_cast<uint8_t>(value & 0xFF), static_cast<uint8_t>(value >> 8)};
    return this->status_comm_result(i2c_write(this->address_, payload, 3));
}

bool I2CDevice::update_register(uint8_t reg, uint8_t mask, uint8_t value)
{
    uint8_t current = 0;
    if (!this->read_byte(reg, &current)) {
        return false;
    }
    const uint8_t updated = static_cast<uint8_t>((current & static_cast<uint8_t>(~mask)) |
                                                 (value & mask));
    return this->write_byte(reg, updated);
}

bool I2CDevice::status_comm_result(bool ok)
{
    this->status_ = ok;
    return ok;
}

}  // namespace i2c

void Component::set_timeout(uint32_t timeout_id, uint32_t delay_ms, std::function<void()> &&callback)
{
    (void)timeout_id;
    auto *context = new std::pair<std::function<void()>, esp_timer_handle_t>(std::move(callback), nullptr);
    esp_timer_handle_t timer = nullptr;
    const esp_timer_create_args_t args = {
        .callback = [](void *arg) {
            auto *pair = static_cast<std::pair<std::function<void()>, esp_timer_handle_t> *>(arg);
            if (pair->first) {
                pair->first();
            }
            esp_timer_delete(pair->second);
            delete pair;
        },
        .arg = context,
        .dispatch_method = ESP_TIMER_TASK,
        .name = "esphome_shim_timeout",
        .skip_unhandled_events = true,
    };
    if (esp_timer_create(&args, &timer) != ESP_OK) {
        delete context;
        return;
    }
    context->second = timer;
    if (esp_timer_start_once(timer, static_cast<uint64_t>(delay_ms) * 1000) != ESP_OK) {
        esp_timer_delete(timer);
        delete context;
    }
}

}  // namespace esphome
