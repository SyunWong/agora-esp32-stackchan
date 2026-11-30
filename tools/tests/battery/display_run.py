"""Render/test actual status_screen.c against a simulated LCD transport."""
from pathlib import Path
import subprocess,tempfile
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
SOURCE=ROOT/'esp-webrtc-solution/solutions/agora_demo/main/status_screen.c'
COMMON=r'''#pragma once
#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>
#include <stdlib.h>
#include <stdio.h>
#define CONFIG_STACKCHAN_STATUS_SCREEN 1
#define ESP_OK 0
#define ESP_FAIL -1
#define ESP_ERR_INVALID_STATE 0x103
#define ESP_ERR_NO_MEM 0x101
#define ESP_ERR_TIMEOUT 0x107
#define MALLOC_CAP_INTERNAL 1
#define MALLOC_CAP_DMA 2
#define DRAM_ATTR
#define IRAM_ATTR
#define pdFALSE 0
#define pdTRUE 1
#define pdMS_TO_TICKS(x) (x)
#define ESP_BOARD_DEVICE_NAME_DISPLAY_LCD "lcd"
#define ESP_LOGI(tag,...) do {if(0){(void)(tag);printf(__VA_ARGS__);}}while(0)
#define ESP_LOGE(tag,...) ESP_LOGI(tag,__VA_ARGS__)
#define ESP_LOGW(tag,...) ESP_LOGI(tag,__VA_ARGS__)
typedef int esp_err_t;
typedef int BaseType_t;
typedef int StaticSemaphore_t;
typedef void *SemaphoreHandle_t;
typedef void *esp_lcd_panel_io_handle_t;
typedef void *esp_lcd_panel_handle_t;
typedef struct {int unused;} esp_lcd_panel_io_event_data_t;
typedef struct {void *panel_handle;void *io_handle;} dev_display_lcd_handles_t;
typedef struct {int cmd; const uint8_t *data;unsigned data_bytes;unsigned delay_ms;} ili9341_lcd_init_cmd_t;
typedef struct {const ili9341_lcd_init_cmd_t *init_cmds;unsigned init_cmds_size;} ili9341_vendor_config_t;
typedef struct {void *vendor_config;} esp_lcd_panel_dev_config_t;
typedef struct {bool (*on_color_trans_done)(void*,esp_lcd_panel_io_event_data_t*,void*);} esp_lcd_panel_io_callbacks_t;
int esp_lcd_new_panel_ili9341(void*,const esp_lcd_panel_dev_config_t*,void**);
void xSemaphoreGiveFromISR(void*,int*);
int xSemaphoreTake(void*,unsigned);
void *xSemaphoreCreateBinaryStatic(void*);
int esp_lcd_panel_draw_bitmap(void*,int,int,int,int,const void*);
const char *esp_err_to_name(int);
void *heap_caps_malloc(size_t,int);
void heap_caps_free(void*);
int esp_board_device_init(const char*);
int esp_board_device_get_handle(const char*,void**);
int esp_board_device_deinit(const char*);
int esp_lcd_panel_io_register_event_callbacks(void*,const esp_lcd_panel_io_callbacks_t*,void*);
unsigned esp_random(void);
'''
with tempfile.TemporaryDirectory() as tmp:
 b=Path(tmp);(b/'common_stubs.h').write_text(COMMON)
 for name in ['sdkconfig.h','esp_attr.h','esp_board_manager.h','esp_board_manager_defs.h','esp_board_manager_includes.h','esp_heap_caps.h','esp_lcd_ili9341.h','esp_lcd_panel_io.h','esp_lcd_panel_ops.h','esp_log.h','esp_random.h','freertos/FreeRTOS.h','freertos/semphr.h']:
  p=b/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text('#include "common_stubs.h"\n')
 for san in [False,True]:
  cmd=['cc','-std=c11','-D_POSIX_C_SOURCE=200809L','-Wall','-Wextra','-Werror',f'-I{b}',f'-DSOURCE="{SOURCE}"',str(HERE/'display.c'),'-o',str(b/'display')]
  if san:cmd+=['-fsanitize=address,undefined','-fno-omit-frame-pointer']
  subprocess.run(cmd,check=True)
  subprocess.run([str(b/'display'),str(b)],check=True)
