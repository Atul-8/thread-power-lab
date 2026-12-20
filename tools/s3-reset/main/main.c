/* Based on esp-idf examples/system/console (CC0/Public Domain): esp_console REPL, moved from stdio/UART0 to USB Serial/JTAG. */

#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include "sdkconfig.h"
#include "driver/gpio.h"
#include "esp_console.h"
#include "esp_err.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#if !CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG
#error "s3-reset REPL must run on USB Serial/JTAG (COM34): set CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG=y"
#endif

#define PIN_C5_BOOT   1   /* XIAO ESP32-S3 silkscreen D0 = GPIO1 -> C5 BOOT strap (low active) */
#define PIN_C5_RESET  2   /* XIAO ESP32-S3 silkscreen D1 = GPIO2 -> C5 RESET/EN (low active) */

#define RESET_PULSE_MS 150
#define BOOT_SETTLE_MS 100
#define DL_DEFAULT_MS  1500

static int p1 = PIN_C5_BOOT;
static int p2 = PIN_C5_RESET;

static bool gpio_valid(int gpio)
{
    return gpio >= 0 && gpio <= 48 && !(gpio >= 22 && gpio <= 25);
}

static esp_err_t cfg_od(int gpio)
{
    gpio_config_t io = {
        .pin_bit_mask = 1ULL << gpio,
        .mode = GPIO_MODE_OUTPUT_OD,
        .pull_up_en = GPIO_PULLUP_ENABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    esp_err_t err = gpio_config(&io);
    if (err != ESP_OK) {
        return err;
    }
    return gpio_set_level((gpio_num_t)gpio, 1);
}

static void release_pin(int gpio)
{
    if (gpio >= 0) {
        gpio_reset_pin((gpio_num_t)gpio);
    }
}

static int cmd_ping(int argc, char **argv)
{
    printf("OK pong p1=%d p2=%d\n", p1, p2);
    return 0;
}

static int cmd_map(int argc, char **argv)
{
    if (argc != 3) {
        printf("ERR usage: map <p1_gpio> <p2_gpio>\n");
        return 1;
    }
    int a = atoi(argv[1]);
    int b = atoi(argv[2]);
    if (!gpio_valid(a) || !gpio_valid(b)) {
        printf("ERR invalid gpio p1=%s p2=%s\n", argv[1], argv[2]);
        return 1;
    }
    release_pin(p1);
    release_pin(p2);
    p1 = a;
    p2 = b;
    esp_err_t e1 = cfg_od(p1);
    esp_err_t e2 = cfg_od(p2);
    if (e1 != ESP_OK || e2 != ESP_OK) {
        printf("ERR gpio_config p1=%d p2=%d\n", p1, p2);
        return 1;
    }
    printf("OK mapped p1=GPIO%d p2=GPIO%d (OD idle high)\n", p1, p2);
    return 0;
}

static int cmd_unmap(int argc, char **argv)
{
    release_pin(p1);
    release_pin(p2);
    p1 = -1;
    p2 = -1;
    printf("OK unmapped\n");
    return 0;
}

static int cmd_reset(int argc, char **argv)
{
    if (p2 < 0) {
        printf("ERR unmapped\n");
        return 1;
    }
    gpio_set_level((gpio_num_t)p2, 0);
    vTaskDelay(pdMS_TO_TICKS(RESET_PULSE_MS));
    gpio_set_level((gpio_num_t)p2, 1);
    printf("OK reset done p2=GPIO%d low %dms\n", p2, RESET_PULSE_MS);
    return 0;
}

static int cmd_boot(int argc, char **argv)
{
    if (p1 < 0 || p2 < 0) {
        printf("ERR unmapped\n");
        return 1;
    }
    gpio_set_level((gpio_num_t)p1, 0);
    vTaskDelay(pdMS_TO_TICKS(BOOT_SETTLE_MS));
    gpio_set_level((gpio_num_t)p2, 0);
    vTaskDelay(pdMS_TO_TICKS(200));
    gpio_set_level((gpio_num_t)p2, 1);
    printf("OK boot held p1=GPIO%d low, p2=GPIO%d pulsed; send 'rel 1' after esptool connects\n", p1, p2);
    return 0;
}

static int cmd_dl(int argc, char **argv)
{
    if (p1 < 0 || p2 < 0) {
        printf("ERR unmapped\n");
        return 1;
    }
    int hold_ms = DL_DEFAULT_MS;
    if (argc >= 2) {
        hold_ms = atoi(argv[1]);
        if (hold_ms < 50 || hold_ms > 60000) {
            printf("ERR dl ms out of range 50..60000\n");
            return 1;
        }
    }
    gpio_set_level((gpio_num_t)p1, 0);
    vTaskDelay(pdMS_TO_TICKS(BOOT_SETTLE_MS));
    gpio_set_level((gpio_num_t)p2, 0);
    vTaskDelay(pdMS_TO_TICKS(RESET_PULSE_MS));
    gpio_set_level((gpio_num_t)p2, 1);
    vTaskDelay(pdMS_TO_TICKS(hold_ms));
    gpio_set_level((gpio_num_t)p1, 1);
    printf("OK dl done\n");
    return 0;
}

static int cmd_hold(int argc, char **argv)
{
    if (argc != 2) {
        printf("ERR usage: hold <1|2>\n");
        return 1;
    }
    if (strcmp(argv[1], "1") == 0) {
        if (p1 < 0) {
            printf("ERR unmapped\n");
            return 1;
        }
        gpio_set_level((gpio_num_t)p1, 0);
        printf("OK p1=GPIO%d held low\n", p1);
    } else if (strcmp(argv[1], "2") == 0) {
        if (p2 < 0) {
            printf("ERR unmapped\n");
            return 1;
        }
        gpio_set_level((gpio_num_t)p2, 0);
        printf("OK p2=GPIO%d held low\n", p2);
    } else {
        printf("ERR usage: hold <1|2>\n");
        return 1;
    }
    return 0;
}

static int cmd_rel(int argc, char **argv)
{
    if (argc != 2) {
        printf("ERR usage: rel <1|2>\n");
        return 1;
    }
    if (strcmp(argv[1], "1") == 0) {
        if (p1 < 0) {
            printf("ERR unmapped\n");
            return 1;
        }
        gpio_set_level((gpio_num_t)p1, 1);
        printf("OK p1=GPIO%d released\n", p1);
    } else if (strcmp(argv[1], "2") == 0) {
        if (p2 < 0) {
            printf("ERR unmapped\n");
            return 1;
        }
        gpio_set_level((gpio_num_t)p2, 1);
        printf("OK p2=GPIO%d released\n", p2);
    } else {
        printf("ERR usage: rel <1|2>\n");
        return 1;
    }
    return 0;
}

void app_main(void)
{
    setvbuf(stdout, NULL, _IONBF, 0);
    esp_log_level_set("*", ESP_LOG_WARN);

    esp_err_t e1 = cfg_od(p1);
    esp_err_t e2 = cfg_od(p2);

    esp_console_repl_t *repl = NULL;
    esp_console_repl_config_t repl_config = ESP_CONSOLE_REPL_CONFIG_DEFAULT();
    repl_config.prompt = "s3>";

    esp_console_cmd_t cmds[] = {
        { .command = "ping",  .help = "reply OK pong p1=<n> p2=<n>", .func = cmd_ping },
        { .command = "map",   .help = "map GPIOs, e.g. map 1 2", .hint = "<p1_gpio> <p2_gpio>", .func = cmd_map },
        { .command = "reset", .help = "pulse P2 low 150ms (C5 RESET)", .func = cmd_reset },
        { .command = "boot",  .help = "BOOT low + RESET pulse, P1 stays low; then rel 1", .func = cmd_boot },
        { .command = "dl",    .help = "BOOT low + RESET pulse, hold <ms>, release BOOT", .hint = "[ms]", .func = cmd_dl },
        { .command = "hold",  .help = "hold P1/P2 low", .hint = "<1|2>", .func = cmd_hold },
        { .command = "rel",   .help = "release P1/P2", .hint = "<1|2>", .func = cmd_rel },
        { .command = "unmap", .help = "reset and release GPIOs", .func = cmd_unmap },
    };
    for (size_t i = 0; i < sizeof(cmds) / sizeof(cmds[0]); i++) {
        ESP_ERROR_CHECK(esp_console_cmd_register(&cmds[i]));
    }

    esp_console_dev_usb_serial_jtag_config_t hw = ESP_CONSOLE_DEV_USB_SERIAL_JTAG_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_console_new_repl_usb_serial_jtag(&hw, &repl_config, &repl));

    /* Must be printed after esp_console_new_repl_usb_serial_jtag(): only then is stdout
       routed to USB Serial/JTAG, so the banner is visible on COM34 instead of UART0. */
    if (e1 != ESP_OK || e2 != ESP_OK) {
        printf("ERR gpio init p1=GPIO%d(%d) p2=GPIO%d(%d)\n", p1, e1, p2, e2);
    }
    printf("OK s3-reset ready p1=GPIO%d(D0) p2=GPIO%d(D1)\n", p1, p2);
    fflush(stdout);

    ESP_ERROR_CHECK(esp_console_start_repl(repl));
}
