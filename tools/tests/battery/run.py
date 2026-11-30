"""Compile real battery logic with fake I2C; no hardware or network access."""
from pathlib import Path
import subprocess,tempfile
HERE=Path(__file__).resolve().parent
SOURCE=HERE.parents[2]/'esp-webrtc-solution/solutions/agora_demo/main/stackchan_battery.c'
STUBS={
'esp_err.h':'''#pragma once
typedef int esp_err_t;
#define ESP_OK 0
#define ESP_FAIL -1
''',
'driver/i2c_master.h':'''#pragma once
#include <stdint.h>
#include <stddef.h>
#include "esp_err.h"
typedef void *i2c_master_dev_handle_t;
typedef void *i2c_master_bus_handle_t;
typedef struct {int dev_addr_length; int device_address; int scl_speed_hz;} i2c_device_config_t;
#define I2C_ADDR_BIT_LEN_7 0
int i2c_master_transmit_receive(void*,const uint8_t*,size_t,uint8_t*,size_t,int);
int i2c_master_transmit(void*,const uint8_t*,size_t,int);
int i2c_master_bus_add_device(void*,const i2c_device_config_t*,void**);
int i2c_master_bus_rm_device(void*);
''',
'esp_board_manager.h':'''#pragma once
#include "esp_err.h"
int esp_board_manager_get_periph_handle(const char*,void**);
''',
'esp_log.h':'''#pragma once
#include <stdio.h>
#define ESP_LOGI(tag,...) do { if(0){(void)(tag);printf(__VA_ARGS__);} }while(0)
#define ESP_LOGW(tag,...) ESP_LOGI(tag,__VA_ARGS__)
'''}
with tempfile.TemporaryDirectory() as tmp:
 build=Path(tmp)
 for name,text in STUBS.items():
  p=build/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text)
 for sanitize in [False,True]:
  cmd=['cc','-std=c11','-Wall','-Wextra','-Werror',f'-I{build}',f'-DSOURCE="{SOURCE}"',str(HERE/'regression.c'),'-o',str(build/'test')]
  if sanitize:cmd+=['-fsanitize=address,undefined','-fno-omit-frame-pointer']
  subprocess.run(cmd,check=True);subprocess.run([str(build/'test')],check=True)
