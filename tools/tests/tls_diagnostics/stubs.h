#pragma once
#include <stdint.h>
typedef void *TaskHandle_t;
TaskHandle_t xTaskGetCurrentTaskHandle(void);
int64_t esp_timer_get_time(void);
typedef struct { int unused; } mbedtls_ssl_config;
typedef void (*test_debug_callback)(void *, int, const char *, int, const char *);
void mbedtls_debug_set_threshold(int);
void mbedtls_ssl_conf_dbg(mbedtls_ssl_config *, test_debug_callback, void *);
void test_log(const char *, ...) __attribute__((format(printf,1,2)));
#define ESP_LOGI(tag, ...) do { (void)(tag); test_log(__VA_ARGS__); } while (0)
