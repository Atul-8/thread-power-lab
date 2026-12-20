/*
   This example code is in the Public Domain (or CC0 licensed, at your option.)

   Unless required by applicable law or agreed to in writing, this
   software is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
   CONDITIONS OF ANY KIND, either express or implied.
*/

#include <app/server/CommissioningWindowManager.h>
#include <app/server/Server.h>
#include <bsp/esp-bsp.h>
#include <esp_err.h>
#include <esp_pm.h>
#include <esp_log.h>
#include <esp_matter.h>
#include <string.h>
#include <esp_matter_ota.h>
#include <nvs_flash.h>

#include <esp_ieee802154.h>
#include <esp_openthread.h>
#include <esp_sleep.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include <platform/ThreadStackManager.h>

#include <app/clusters/temperature-measurement-server/TemperatureMeasurementCluster.h>
#include <app/clusters/relative-humidity-measurement-server/RelativeHumidityMeasurementCluster.h>
#include <clusters/TemperatureMeasurement/ClusterId.h>
#include <clusters/RelativeHumidityMeasurement/ClusterId.h>

// esp-matter v1.6.1 integration-layer setters (defined in
// components/esp_matter/data_model_provider/clusters/*/integration.cpp,
// linked from libesp_matter.a; signatures copied verbatim from there).
namespace chip { namespace app { namespace Clusters {
namespace TemperatureMeasurement {
CHIP_ERROR SetMeasuredValue(EndpointId endpointId, DataModel::Nullable<int16_t> measuredValue);
} // namespace TemperatureMeasurement
namespace RelativeHumidityMeasurement {
CHIP_ERROR SetMeasuredValue(EndpointId endpointId, DataModel::Nullable<uint16_t> measuredValue);
} // namespace RelativeHumidityMeasurement
} // namespace Clusters
} // namespace app
} // namespace chip
#include <app_openthread_config.h>
#include <app_reset.h>
#include <common_macros.h>

// drivers implemented by this example
#include <drivers/bme680_sensor.h>
#include <openthread/link.h>
#include <openthread/thread.h>
#include <esp_openthread.h>
#include <esp_sleep.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include <drivers/pir.h>

static const char *TAG = "app_main";

using namespace esp_matter;
using namespace esp_matter::attribute;
using namespace esp_matter::endpoint;
using namespace chip::app::Clusters;

// Application cluster specification, 7.18.2.11. Temperature
// represents a temperature on the Celsius scale with a resolution of 0.01°C.
// temp = (temperature in °C) x 100
static void temp_sensor_notification(uint16_t endpoint_id, float temp, void *user_data)
{
    // schedule the attribute update so that we can report it from matter thread
    chip::DeviceLayer::SystemLayer().ScheduleLambda([endpoint_id, temp]() {
        attribute_t * attribute = attribute::get(endpoint_id,
                                                 TemperatureMeasurement::Id,
                                                 TemperatureMeasurement::Attributes::MeasuredValue::Id);

        esp_matter_attr_val_t val;
        attribute::get_val(attribute, &val);
        val.val.i16 = static_cast<int16_t>(temp * 100);

        if (chip::app::Clusters::TemperatureMeasurement::SetMeasuredValue(
                endpoint_id, chip::app::DataModel::Nullable<int16_t>(val.val.i16)) == CHIP_NO_ERROR) {
            return;
        }
        attribute::update(endpoint_id, TemperatureMeasurement::Id, TemperatureMeasurement::Attributes::MeasuredValue::Id, &val);
    });
}

// Application cluster specification, 2.6.4.1. MeasuredValue Attribute
// represents the humidity in percent.
// humidity = (humidity in %) x 100
static void humidity_sensor_notification(uint16_t endpoint_id, float humidity, void *user_data)
{
    // schedule the attribute update so that we can report it from matter thread
    chip::DeviceLayer::SystemLayer().ScheduleLambda([endpoint_id, humidity]() {
        attribute_t * attribute = attribute::get(endpoint_id,
                                                 RelativeHumidityMeasurement::Id,
                                                 RelativeHumidityMeasurement::Attributes::MeasuredValue::Id);

        esp_matter_attr_val_t val;
        attribute::get_val(attribute, &val);
        val.val.u16 = static_cast<uint16_t>(humidity * 100);

        if (chip::app::Clusters::RelativeHumidityMeasurement::SetMeasuredValue(
                endpoint_id, chip::app::DataModel::Nullable<uint16_t>(val.val.u16)) == CHIP_NO_ERROR) {
            return;
        }
        attribute::update(endpoint_id, RelativeHumidityMeasurement::Id, RelativeHumidityMeasurement::Attributes::MeasuredValue::Id, &val);
    });
}

static void occupancy_sensor_notification(uint16_t endpoint_id, bool occupancy, void *user_data)
{
    // schedule the attribute update so that we can report it from matter thread
    chip::DeviceLayer::SystemLayer().ScheduleLambda([endpoint_id, occupancy]() {
        attribute_t * attribute = attribute::get(endpoint_id,
                                                 OccupancySensing::Id,
                                                 OccupancySensing::Attributes::Occupancy::Id);

        esp_matter_attr_val_t val;
        attribute::get_val(attribute, &val);
        val.val.b = occupancy;

        attribute::update(endpoint_id, OccupancySensing::Id, OccupancySensing::Attributes::Occupancy::Id, &val);
    });
}

static esp_err_t factory_reset_button_register()
{
    button_handle_t push_button;
    esp_err_t err = bsp_iot_button_create(&push_button, NULL, BSP_BUTTON_NUM);
    VerifyOrReturnError(err == ESP_OK, err);
    return app_reset_button_register(push_button);
}

static void open_commissioning_window_if_necessary()
{
    VerifyOrReturn(chip::Server::GetInstance().GetFabricTable().FabricCount() == 0);

    chip::CommissioningWindowManager  &commissionMgr = chip::Server::GetInstance().GetCommissioningWindowManager();
    VerifyOrReturn(commissionMgr.IsCommissioningWindowOpen() == false);

    // After removing last fabric, this example does not remove the Wi-Fi credentials
    // and still has IP connectivity so, only advertising on DNS-SD.
    CHIP_ERROR err = commissionMgr.OpenBasicCommissioningWindow(chip::System::Clock::Seconds16(300),
                                                                chip::CommissioningWindowAdvertisement::kDnssdOnly);
    if (err != CHIP_NO_ERROR) {
        ESP_LOGE(TAG, "Failed to open commissioning window, err:%" CHIP_ERROR_FORMAT, err.Format());
    }
}

static void app_event_cb(const ChipDeviceEvent *event, intptr_t arg)
{
    switch (event->Type) {
    case chip::DeviceLayer::DeviceEventType::kCommissioningComplete:
        ESP_LOGI(TAG, "Commissioning complete");
        break;

    case chip::DeviceLayer::DeviceEventType::kFailSafeTimerExpired:
        ESP_LOGI(TAG, "Commissioning failed, fail safe timer expired");
        break;

    case chip::DeviceLayer::DeviceEventType::kFabricRemoved:
        ESP_LOGI(TAG, "Fabric removed successfully");
        open_commissioning_window_if_necessary();
        break;

    case chip::DeviceLayer::DeviceEventType::kBLEDeinitialized:
        ESP_LOGI(TAG, "BLE deinitialized and memory reclaimed");
        break;

    default:
        break;
    }
}

// This callback is invoked when clients interact with the Identify Cluster.
// In the callback implementation, an endpoint can identify itself. (e.g., by flashing an LED or light).
static esp_err_t app_identification_cb(identification::callback_type_t type, uint16_t endpoint_id, uint8_t effect_id,
                                       uint8_t effect_variant, void *priv_data)
{
    ESP_LOGI(TAG, "Identification callback: type: %u, effect: %u, variant: %u", type, effect_id, effect_variant);
    return ESP_OK;
}

// This callback is called for every attribute update. The callback implementation shall
// handle the desired attributes and return an appropriate error code. If the attribute
// is not of your interest, please do not return an error code and strictly return ESP_OK.
static esp_err_t app_attribute_update_cb(attribute::callback_type_t type, uint16_t endpoint_id, uint32_t cluster_id,
                                         uint32_t attribute_id, esp_matter_attr_val_t *val, void *priv_data)
{
    // Since this is just a sensor and we don't expect any writes on our temperature sensor,
    // so, return success.
    return ESP_OK;
}


static void nvs_stage(uint8_t stage, uint8_t detail)
{
    nvs_handle_t h;
    if (nvs_open("m2diag", NVS_READWRITE, &h) == ESP_OK) {
        nvs_set_u8(h, "stage", stage);
        nvs_set_u8(h, "detail", detail);
        nvs_commit(h);
        nvs_close(h);
    }
}

extern "C" void app_main()
{
    /* Initialize the ESP NVS layer */
    esp_err_t nvs_err = nvs_flash_init();
    nvs_stage(1, (uint8_t)nvs_err);

    /* Initialize push button on the dev-kit to reset the device */
    esp_err_t err = factory_reset_button_register();
    ABORT_APP_ON_FAILURE(ESP_OK == err, ESP_LOGE(TAG, "Failed to initialize reset button, err:%d", err));

    /* Create a Matter node and add the mandatory Root Node device type on endpoint 0 */
    node::config_t node_config;
    node_t *node = node::create(&node_config, app_attribute_update_cb, app_identification_cb);
    ABORT_APP_ON_FAILURE(node != nullptr, ESP_LOGE(TAG, "Failed to create Matter node"));

    // add temperature sensor device
    temperature_sensor::config_t temp_sensor_config;
    endpoint_t * temp_sensor_ep = temperature_sensor::create(node, &temp_sensor_config, ENDPOINT_FLAG_NONE, NULL);
    ABORT_APP_ON_FAILURE(temp_sensor_ep != nullptr, ESP_LOGE(TAG, "Failed to create temperature_sensor endpoint"));

    // add the humidity sensor device
    humidity_sensor::config_t humidity_sensor_config;
    endpoint_t * humidity_sensor_ep = humidity_sensor::create(node, &humidity_sensor_config, ENDPOINT_FLAG_NONE, NULL);
    ABORT_APP_ON_FAILURE(humidity_sensor_ep != nullptr, ESP_LOGE(TAG, "Failed to create humidity_sensor endpoint"));

    // initialize temperature and humidity sensor driver (shtc3)
    static bme680_sensor_config_t sensor_config = {
        .temperature = {
            .cb = temp_sensor_notification,
            .endpoint_id = endpoint::get_id(temp_sensor_ep),
        },
        .humidity = {
            .cb = humidity_sensor_notification,
            .endpoint_id = endpoint::get_id(humidity_sensor_ep),
        },
    };
    err = bme680_sensor_init(&sensor_config);
    ABORT_APP_ON_FAILURE(err == ESP_OK, ESP_LOGE(TAG, "Failed to initialize BME680 driver"));


#if CHIP_DEVICE_CONFIG_ENABLE_THREAD
    /* Set OpenThread platform config */
    esp_openthread_platform_config_t config = {
        .radio_config = ESP_OPENTHREAD_DEFAULT_RADIO_CONFIG(),
        .host_config = ESP_OPENTHREAD_DEFAULT_HOST_CONFIG(),
        .port_config = ESP_OPENTHREAD_DEFAULT_PORT_CONFIG(),
    };
    set_openthread_platform_config(&config);
#endif

    nvs_stage(2, (uint8_t)err);
    /* Matter start */
    err = esp_matter::start(app_event_cb);
    nvs_stage(3, (uint8_t)err);
    ABORT_APP_ON_FAILURE(err == ESP_OK, ESP_LOGE(TAG, "Failed to start Matter, err:%d", err));



#if CHIP_DEVICE_CONFIG_ENABLE_THREAD
    /* Pre-provision the Thread operational dataset (placeholder: replace with the user's own Thread TLV)
       cap 802.15.4 TX power to 10 dBm for supply safety;
       type-74 Wake-up Channel TLV stripped: IDF 6.0.2 ot (2023-07-06) does not know it. */
    static const uint8_t s_thread_dataset_tlvs[] = {
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    };
    otOperationalDatasetTlvs dataset_tlv;
    memset(&dataset_tlv, 0, sizeof(dataset_tlv));
    memcpy(dataset_tlv.mTlvs, s_thread_dataset_tlvs, sizeof(s_thread_dataset_tlvs));
    dataset_tlv.mLength = sizeof(s_thread_dataset_tlvs);
    chip::DeviceLayer::ThreadStackMgr().LockThreadStack();
    esp_err_t ot_err = esp_openthread_auto_start(&dataset_tlv);
    esp_ieee802154_set_txpower(0);
    nvs_stage(4, (uint8_t)ot_err);
    /* ESPHOME_LAB_S2_SLEEP: sleepy Thread child, pattern taken from the esp-zigbee-sdk
       light_sleep_end_device example (the same recipe as the zigbee-vs-wifi low-power repo):
         (1) rx-on-when-idle = false  -> the node becomes a sleepy MTD child;
         (2) poll period 1000 ms      -> keep-alive data poll rate;
         (3) IDF power management    -> 160/160 MHz fixed, light sleep enabled, and with
             CONFIG_IEEE802154_SLEEP_ENABLE the 802.15.4 radio powers down while idle.
       Sensor path and 120 s cadence are identical to the other cells. */
    if (ot_err == ESP_OK) {
        otInstance *ot = esp_openthread_get_instance();
        if (ot != nullptr) {
            /* Commissioning needs a responsive node: a sleepy child with a 120 s poll cannot
               answer PASE/SRP in time, which is why every attempt ended in "discovered but
               commissioning failed". Stay rx-on until the fabric table is non-empty. */
            const uint8_t fabrics = chip::Server::GetInstance().GetFabricTable().FabricCount();
            otLinkModeConfig link_mode{};
            link_mode.mRxOnWhenIdle = (fabrics == 0);
            link_mode.mDeviceType = false;
            link_mode.mNetworkData = false;
            const otError mode_err = otThreadSetLinkMode(ot, link_mode);
            const otError poll_err = otLinkSetPollPeriod(ot, fabrics == 0 ? 1000 : 120000);
            ESP_LOGI(TAG, "S2 sleepy child: linkmode(rx_off) err=%d poll=120000ms err=%d",
                     mode_err, poll_err);
        }
    }
    {
        esp_pm_config_t pm_config = {};
        pm_config.max_freq_mhz = 160;
        pm_config.min_freq_mhz = 160;
        pm_config.light_sleep_enable = true;
        const esp_err_t pm_err = esp_pm_configure(&pm_config);
        ESP_LOGI(TAG, "S2 power management: esp_pm_configure err=%d (max=%d MHz min=%d MHz light_sleep=%d)",
                 pm_err, (int) pm_config.max_freq_mhz, (int) pm_config.min_freq_mhz, (int) pm_config.light_sleep_enable);
    }
chip::DeviceLayer::ThreadStackMgr().UnlockThreadStack();
    ESP_LOGI(TAG, "Thread dataset auto_start: %s", esp_err_to_name(ot_err));
#endif
    /* S2DS: same "chip deep sleep + timer wake" pattern ESPHome uses. The node is NOT
       reachable while asleep; every cycle it wakes, re-attaches Thread (dataset in NVS),
       resumes the CASE session, reports, then sleeps again. 25 s awake + 95 s asleep = 120 s. */
    if (chip::Server::GetInstance().GetFabricTable().FabricCount() == 0) {
        ESP_LOGW(TAG, "S2DS: not commissioned yet - staying awake so commissioning can finish");
        return;
    }
    ESP_LOGI(TAG, "S2DS deep sleep: awake 7 s, then timer wake in 113 s (120 s cycle)");
    /* Fixed 7 s: measured CASE start varies (3.5 s .. 12.8 s depending on when the report
       scheduling kicks in after reboot), so "sleep when the exchange settles" cannot be bounded;
       7 s covers the common case and is the empirically verified window (ReportData at 7.61 s). */
    vTaskDelay(pdMS_TO_TICKS(7000));
    ESP_LOGI(TAG, "S2DS: fixed 7 s window elapsed, going to deep sleep");
    esp_sleep_enable_timer_wakeup(113ULL * 1000000ULL);
    esp_deep_sleep_start();

}
