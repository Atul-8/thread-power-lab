// Minimal ESPHome compatibility layer so that ESPHome's OWN BME680 driver
// (drivers/esphome_bme680/bme680.cpp|h, copied verbatim from esphome 2026.11.3, GPL-3.0 C++ runtime) can run
// inside the esp-matter example. Only the symbols that driver touches are implemented; the
// driver file itself is untouched, so the register sequence, calibration math, oversampling,
// IIR filter and heater handling are exactly the code the ESPHome cells run.
#pragma once

#include <cmath>
#include <cstdarg>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <functional>
#include <string>
#include <type_traits>
#include <utility>

// ------------------------------------------------------------------ logging plumbing ---------
namespace esphome {

// ESPHome treats a LogString pointer as "the string itself" (see core/log.h: LOG_STR casts a
// string literal to const LogString*), so the type stays opaque here.
struct LogString;

#define LOG_STR(s) (reinterpret_cast<const ::esphome::LogString *>(s))
#define LOG_STR_ARG(s) (reinterpret_cast<const char *>(s))
#define LOG_STR_LITERAL(s) (reinterpret_cast<const char *>(s))

}  // namespace esphome

#ifdef USE_ESP32
#include <esp_log.h>
#else
#include "esp_log.h"  // host stub for syntax checks
#endif

#define ESP_LOG_MSG_COMM_FAIL "Communication with BME680 failed"

namespace esphome {
namespace shim {

void log(int level, const char *tag, const char *format, ...);

}  // namespace shim
}  // namespace esphome

#ifndef ESP_LOGCONFIG
#define ESP_LOGCONFIG(tag, ...) ::esphome::shim::log(ESP_LOG_INFO, tag, __VA_ARGS__)
#endif
#ifndef ESP_LOGD
#define ESP_LOGD(tag, ...) ::esphome::shim::log(ESP_LOG_DEBUG, tag, __VA_ARGS__)
#endif
#ifndef ESP_LOGV
#define ESP_LOGV(tag, ...) ::esphome::shim::log(ESP_LOG_VERBOSE, tag, __VA_ARGS__)
#endif
#ifndef ESP_LOGW
#define ESP_LOGW(tag, ...) ::esphome::shim::log(ESP_LOG_WARN, tag, __VA_ARGS__)
#endif
#ifndef ESP_LOGE
#define ESP_LOGE(tag, ...) ::esphome::shim::log(ESP_LOG_ERROR, tag, __VA_ARGS__)
#endif

// progmem macros (no-ops on ESP32, where string literals already live in flash)
#ifndef PROGMEM
#define PROGMEM
#endif
#ifndef ESPHOME_LOG_TAG
#define ESPHOME_LOG_TAG(name, tag) static constexpr const char *const name = tag
#endif

#define ESPHOME_SHIM_ARG_COUNT(...) \
  ESPHOME_SHIM_ARG_COUNT_(__VA_ARGS__, 16, 15, 14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1)
#define ESPHOME_SHIM_ARG_COUNT_(a1, a2, a3, a4, a5, a6, a7, a8, a9, a10, a11, a12, a13, a14, a15, a16, n, ...) n

// Mirrors ESPHome's PROGMEM_STRING_TABLE: LAST_INDEX + get_log_str(index, last_index).
#define PROGMEM_STRING_TABLE(Name, ...)                                                  \
  struct Name {                                                                          \
    static constexpr uint8_t LAST_INDEX = ESPHOME_SHIM_ARG_COUNT(__VA_ARGS__) - 1;        \
    static const ::esphome::LogString *get_log_str(uint8_t index, uint8_t last_index) {   \
      static const char *const kTable[] = {__VA_ARGS__};                                  \
      return LOG_STR(kTable[index <= last_index ? index : last_index]);                   \
    }                                                                                     \
  }

// ------------------------------------------------------------------ core/components ---------
namespace esphome {

class Component {
 public:
  virtual ~Component() = default;
  virtual void setup() {}
  virtual void dump_config() {}
  void mark_failed() { this->failed_ = true; }
  void mark_failed(const char *message) {
    this->failed_ = true;
    ESP_LOGE("esphome_shim", "mark_failed: %s", message ? message : "");
  }
  void mark_failed(const LogString *message) {
    this->failed_ = true;
    ESP_LOGE("esphome_shim", "mark_failed: %s", message ? LOG_STR_ARG(message) : "");
  }
  void status_set_warning() { ESP_LOGW("esphome_shim", "status: warning"); }
  void status_clear_warning() {}
  void set_timeout(uint32_t timeout_id, uint32_t delay_ms, std::function<void()> &&callback);
  bool is_failed() const { return this->failed_; }

 protected:
  bool failed_{false};
};

class PollingComponent : public Component {
 public:
  void set_update_interval(uint32_t interval_ms) { this->update_interval_ = interval_ms; }
  virtual void update() {}
  uint32_t get_update_interval() const { return this->update_interval_; }

 protected:
  uint32_t update_interval_{60000};
};

inline void log_update_interval(const char *tag, PollingComponent *component) {
  (void)tag;
  (void)component;
}

uint32_t millis();
void delay(uint32_t ms);

enum GPIOState : uint8_t { LOW = 0, HIGH = 1 };

// helpers.h subset used by the BME680 driver
constexpr uint16_t encode_uint16(uint8_t msb, uint8_t lsb) {
  return static_cast<uint16_t>((static_cast<uint16_t>(msb) << 8) | static_cast<uint16_t>(lsb));
}

constexpr uint32_t encode_uint32(uint8_t b0, uint8_t b1, uint8_t b2, uint8_t b3) {
  return (static_cast<uint32_t>(b0) << 24) | (static_cast<uint32_t>(b1) << 16) |
         (static_cast<uint32_t>(b2) << 8) | static_cast<uint32_t>(b3);
}

constexpr uint32_t encode_uint24(uint8_t b0, uint8_t b1, uint8_t b2) {
  return (static_cast<uint32_t>(b0) << 16) | (static_cast<uint32_t>(b1) << 8) |
         static_cast<uint32_t>(b2);
}

template<typename T, std::enable_if_t<std::is_integral<T>::value, int> = 0>
constexpr T encode_value(const uint8_t *bytes) {
  T value = 0;
  for (size_t i = 0; i < sizeof(T); i++) {
    value |= static_cast<T>(bytes[i]) << (8 * i);
  }
  return value;
}

template<typename T, std::enable_if_t<std::is_integral<T>::value, int> = 0>
constexpr T encode_value_le(const uint8_t *bytes) {
  T value = 0;
  for (size_t i = 0; i < sizeof(T); i++) {
    value |= static_cast<T>(bytes[i]) << (8 * i);
  }
  return value;
}

template<typename T, std::enable_if_t<std::is_integral<T>::value, int> = 0>
constexpr T encode_value_be(const uint8_t *bytes) {
  T value = 0;
  for (size_t i = 0; i < sizeof(T); i++) {
    value = static_cast<T>((value << 8) | bytes[i]);
  }
  return value;
}

}  // namespace esphome

#define LOG_UPDATE_INTERVAL(this_ptr) (void) 0

// ------------------------------------------------------------------ i2c device --------------
namespace esphome {
namespace i2c {

class I2CDevice {
 public:
  virtual ~I2CDevice() = default;
  void set_i2c_address(uint8_t address) { this->address_ = address; }
  uint8_t get_i2c_address() const { return this->address_; }

  bool read_byte(uint8_t reg, uint8_t *value);
  bool read_bytes(uint8_t reg, uint8_t *data, size_t len);
  bool write_byte(uint8_t reg, uint8_t value);
  bool write_byte_16(uint8_t reg, uint16_t value);
  /// read-modify-write: (current & ~mask) | (value & mask)
  bool update_register(uint8_t reg, uint8_t mask, uint8_t value);
  bool status_comm_result(bool ok);

  bool status_{true};

 protected:
  uint8_t address_{0x76};
};

}  // namespace i2c
}  // namespace esphome

#define LOG_I2C_DEVICE(this_ptr) ESP_LOGCONFIG("i2c", "  Address: 0x%02X", (this_ptr)->get_i2c_address())
#define LOG_SENSOR(prefix, type, obj) ((void) 0)
#define PUBLISH_STATE(sensor, state) \
  do {                               \
    if ((sensor) != nullptr) {       \
      (sensor)->publish_state(state); \
    }                                \
  } while (0)

// ------------------------------------------------------------------ sensors -----------------
namespace esphome {
namespace sensor {

class Sensor {
 public:
  void publish_state(float state) {
    this->state = state;
    this->has_state_ = true;
    if (this->callback_) {
      this->callback_(state);
    }
  }
  float get_state() const { return this->state; }
  bool has_state() const { return this->has_state_; }
  void set_callback(std::function<void(float)> callback) { this->callback_ = std::move(callback); }

  float state{NAN};
  bool has_state_{false};
  std::function<void(float)> callback_;
};

}  // namespace sensor
}  // namespace esphome

// ESPHome's SUB_SENSOR macro: sensor pointer + setter/getter.
#define SUB_SENSOR(name)                                                        \
 public:                                                                        \
  void set_##name##_sensor(::esphome::sensor::Sensor *sensor) {                 \
    this->name##_sensor_ = sensor;                                              \
  }                                                                             \
  ::esphome::sensor::Sensor *get_##name##_sensor() const {                      \
    return this->name##_sensor_;                                                \
  }                                                                             \
                                                                                \
 protected:                                                                     \
  ::esphome::sensor::Sensor *name##_sensor_{nullptr};
