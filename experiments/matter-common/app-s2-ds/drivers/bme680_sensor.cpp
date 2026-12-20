// Adapter: runs ESPHome's own BME680 driver (vendored verbatim under drivers/esphome_bme680/,
// GPL-3.0 C++ runtime; see root ATTRIBUTION.md) inside the esp-matter sensors example, so the
// Matter and ESPHome cells read the sensor with literally the same code and configuration.
//
// Public API is unchanged (bme680_sensor.h), so app_main.cpp only ever talks to this adapter.
#include "bme680_sensor.h"

#include <driver/i2c.h>
#include <esp_check.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>

#include "bme680.h"
#include "esphome_shim.h"

static const char *TAG = "bme680_sensor";

#define BME680_I2C_PORT I2C_NUM_0

namespace {

bme680_sensor_config_t *s_config = nullptr;
esp_timer_handle_t s_poll_timer = nullptr;
esp_timer_handle_t s_warmup_timer = nullptr;
esphome::bme680::BME680Component *s_driver = nullptr;
esphome::sensor::Sensor s_temperature;  // NOLINT
esphome::sensor::Sensor s_humidity;     // NOLINT
uint32_t s_i2c_frequency_hz = 100000;

void publish_temperature(float value)
{
    if (s_config != nullptr && s_config->temperature.cb != nullptr) {
        s_config->temperature.cb(s_config->temperature.endpoint_id, value, s_config->user_data);
    }
}

void publish_humidity(float value)
{
    if (s_config != nullptr && s_config->humidity.cb != nullptr) {
        s_config->humidity.cb(s_config->humidity.endpoint_id, value, s_config->user_data);
    }
}

void poll(void *arg)
{
    (void)arg;
    if (s_driver != nullptr) {
        s_driver->update();
    }
}

esp_err_t i2c_bus_init(const bme680_sensor_config_t *config)
{
    i2c_config_t conf = {};
    conf.mode = I2C_MODE_MASTER;
    conf.sda_io_num = static_cast<gpio_num_t>(config->i2c_sda);
    conf.scl_io_num = static_cast<gpio_num_t>(config->i2c_scl);
    conf.sda_pullup_en = GPIO_PULLUP_ENABLE;
    conf.scl_pullup_en = GPIO_PULLUP_ENABLE;
    conf.master.clk_speed = config->i2c_frequency_hz;
    conf.clk_flags = 0;
    ESP_RETURN_ON_ERROR(i2c_param_config(BME680_I2C_PORT, &conf), TAG, "i2c_param_config");
    const esp_err_t err = i2c_driver_install(BME680_I2C_PORT, conf.mode, 0, 0, 0);
    if (err != ESP_OK && err != ESP_ERR_INVALID_STATE) {
        return err;
    }
    s_i2c_frequency_hz = config->i2c_frequency_hz;
    return ESP_OK;
}

}  // namespace

namespace esphome {
namespace i2c {

i2c_port_t shim_i2c_port()
{
    return BME680_I2C_PORT;
}

uint32_t shim_i2c_frequency_hz()
{
    return s_i2c_frequency_hz;
}

}  // namespace i2c
}  // namespace esphome

esp_err_t bme680_sensor_init(bme680_sensor_config_t *config)
{
    if (config == nullptr) {
        return ESP_ERR_INVALID_ARG;
    }
    s_config = config;
    ESP_RETURN_ON_ERROR(i2c_bus_init(config), TAG, "i2c init");

    s_temperature.set_callback(publish_temperature);
    s_humidity.set_callback(publish_humidity);

    s_driver = new esphome::bme680::BME680Component();  // NOLINT(cppcoreguidelines-owning-memory)
    s_driver->set_i2c_address(config->i2c_address);
    s_driver->set_update_interval(config->interval_ms);
    s_driver->set_temperature_oversampling(esphome::bme680::BME680_OVERSAMPLING_8X);
    s_driver->set_pressure_oversampling(esphome::bme680::BME680_OVERSAMPLING_4X);
    s_driver->set_humidity_oversampling(esphome::bme680::BME680_OVERSAMPLING_4X);
    s_driver->set_iir_filter(esphome::bme680::BME680_IIR_FILTER_3X);
    s_driver->set_heater(config->heater_temperature_c, config->heater_duration_ms);
    s_driver->set_temperature_sensor(&s_temperature);
    s_driver->set_humidity_sensor(&s_humidity);

    s_driver->setup();
    if (s_driver->is_failed()) {
        ESP_LOGE(TAG, "BME680 setup failed (chip id / calibration read)");
        return ESP_FAIL;
    }
    s_driver->dump_config();

    const esp_timer_create_args_t poll_args = {
        .callback = poll,
        .arg = nullptr,
        .dispatch_method = ESP_TIMER_TASK,
        .name = "bme680_poll",
        .skip_unhandled_events = true,
    };
    ESP_RETURN_ON_ERROR(esp_timer_create(&poll_args, &s_poll_timer), TAG, "esp_timer_create(poll)");
    ESP_RETURN_ON_ERROR(esp_timer_start_periodic(s_poll_timer,
                                                 static_cast<uint64_t>(config->interval_ms) * 1000),
                        TAG, "esp_timer_start_periodic");

    const esp_timer_create_args_t warmup_args = {
        .callback = poll,
        .arg = nullptr,
        .dispatch_method = ESP_TIMER_TASK,
        .name = "bme680_first",
        .skip_unhandled_events = true,
    };
    if (esp_timer_create(&warmup_args, &s_warmup_timer) == ESP_OK) {
        esp_timer_start_once(s_warmup_timer, 2ULL * 1000 * 1000);  // first sample after 2 s
    }
    ESP_LOGI(TAG, "BME680 (ESPHome driver) ready: %u ms cadence, heater %u C / %u ms",
             static_cast<unsigned>(config->interval_ms),
             static_cast<unsigned>(config->heater_temperature_c),
             static_cast<unsigned>(config->heater_duration_ms));
    return ESP_OK;
}
