#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
typedef int esp_err_t;
#define ESP_OK 0
#define ESP_FAIL -1
#define ESP_ERR_INVALID_STATE -2
#define I2C_ADDR_BIT_LEN_7 0
#define UART_NUM_1 1
#define UART_DATA_8_BITS 8
#define UART_PARITY_DISABLE 0
#define UART_STOP_BITS_1 1
#define UART_HW_FLOWCTRL_DISABLE 0
#define UART_SCLK_DEFAULT 0
#define UART_PIN_NO_CHANGE -1
#define IO_EXPANDER_OUTPUT 0
#define MALLOC_CAP_SPIRAM 1
#define MALLOC_CAP_8BIT 2
#define NVS_READONLY 0
#define configTICK_RATE_HZ 100
typedef uint32_t TickType_t;
#define pdMS_TO_TICKS(n) ((TickType_t)(n) * configTICK_RATE_HZ / 1000)
void motion_test_log(const char *,const char *,...) __attribute__((format(printf,2,3)));
#define ESP_LOGI(tag,...) motion_test_log(tag,__VA_ARGS__)
#define ESP_LOGE ESP_LOGI
typedef struct fake_i2c { int address; } *i2c_master_dev_handle_t;
typedef void *i2c_master_bus_handle_t;
typedef struct { int dev_addr_length, device_address, scl_speed_hz; } i2c_device_config_t;
typedef struct { int baud_rate, data_bits, parity, stop_bits, flow_ctrl, source_clk; } uart_config_t;
typedef struct fake_expander *esp_io_expander_handle_t;
struct fake_expander {
    uint32_t output, direction;
    esp_err_t (*read_output_reg)(esp_io_expander_handle_t, uint32_t *);
};
typedef uint32_t StackType_t;
typedef int StaticTask_t;
typedef void *TaskHandle_t;
typedef int nvs_handle_t;
esp_err_t i2c_master_transmit_receive(i2c_master_dev_handle_t,const void *,size_t,void *,size_t,int);
esp_err_t i2c_master_transmit(i2c_master_dev_handle_t,const void *,size_t,int);
esp_err_t i2c_master_bus_add_device(i2c_master_bus_handle_t,const i2c_device_config_t *,i2c_master_dev_handle_t *);
esp_err_t i2c_master_bus_rm_device(i2c_master_dev_handle_t);
esp_err_t esp_board_manager_get_device_handle(const char *,void **);
esp_err_t esp_board_manager_get_periph_handle(const char *,void **);
esp_err_t esp_io_expander_set_dir(esp_io_expander_handle_t,uint32_t,int);
esp_err_t esp_io_expander_set_level(esp_io_expander_handle_t,uint32_t,int);
esp_err_t uart_driver_install(int,int,int,int,void *,int);
esp_err_t uart_driver_delete(int);
esp_err_t uart_param_config(int,const uart_config_t *);
esp_err_t uart_set_pin(int,int,int,int,int);
esp_err_t uart_set_rx_full_threshold(int,int);
esp_err_t uart_set_rx_timeout(int,int);
esp_err_t uart_flush_input(int);
int uart_write_bytes(int,const void *,size_t);
esp_err_t uart_wait_tx_done(int,int);
int uart_read_bytes(int,void *,size_t,unsigned);
esp_err_t uart_get_buffered_data_len(int,size_t *);
int64_t esp_timer_get_time(void);
void *heap_caps_malloc(size_t,unsigned);
void heap_caps_free(void *);
TaskHandle_t xTaskCreateStaticPinnedToCore(void (*)(void *),const char *,unsigned,void *,int,StackType_t *,StaticTask_t *,int);
void vTaskDelay(unsigned);
void vTaskSuspend(TaskHandle_t);
esp_err_t nvs_flash_init(void);
esp_err_t nvs_open(const char *,int,nvs_handle_t *);
esp_err_t nvs_get_i32(nvs_handle_t,const char *,int32_t *);
void nvs_close(nvs_handle_t);
