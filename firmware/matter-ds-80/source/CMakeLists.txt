idf_component_register(SRC_DIRS          "." "drivers" "drivers/esphome_bme680" "drivers/esphome_shim"
                       PRIV_INCLUDE_DIRS "." "drivers" "drivers/esphome_bme680" "drivers/esphome_shim" "${ESP_MATTER_PATH}/examples/common/utils"
                       PRIV_REQUIRES driver esp_matter openthread ieee802154 app_reset esp_bsp_generic nvs_flash)

target_compile_options(${COMPONENT_LIB} PRIVATE "-DCHIP_HAVE_CONFIG_H")
