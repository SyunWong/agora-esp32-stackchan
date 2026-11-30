#!/usr/bin/env python3
"""Run the real firmware state machine with simulated HTTP, RTC and touch input.

No serial access, cloud requests, credentials, firmware build or device writes.
Requires a C11 compiler and the already-present nested cJSON component.
"""
import argparse
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
APP = HERE.parents[2] / "esp-webrtc-solution/solutions/agora_demo"
CJSON = APP / "managed_components/espressif__cjson/cJSON"
STUBS = {
    "lwip/sockets.h": """#pragma once
#include <stddef.h>
typedef unsigned int socklen_t;
#define IPPROTO_TCP 6
#define TCP_NODELAY 1
int setsockopt(int, int, int, const void *, socklen_t);
int getsockopt(int, int, int, void *, socklen_t *);
""",
    "stackchan_tls_diagnostics.h": "#pragma once\nvoid stackchan_tls_diagnostics_begin(unsigned);\nvoid stackchan_tls_diagnostics_end(void);\n",
    "stackchan_afe.h": "#pragma once\n#include <stdbool.h>\nvoid stackchan_afe_set_human_call(bool enabled);\n",
    "stackchan_motion.h": """#pragma once
#include <stdbool.h>
#include "esp_http_client.h"
typedef enum { STACKCHAN_MOTION_REST, STACKCHAN_MOTION_ATTENTIVE,
               STACKCHAN_MOTION_HOLD, STACKCHAN_MOTION_OFF } stackchan_motion_pose_t;
esp_err_t stackchan_motion_init(void);
void stackchan_motion_request(stackchan_motion_pose_t);
bool stackchan_motion_settled(void);
""",
    "common.h": """#pragma once
#include <stdbool.h>
bool network_is_connected(void);
int start_webrtc(const char *, const char *);
int stop_webrtc(void);
bool webrtc_is_connected(void);
bool webrtc_needs_restart(void);
void webrtc_set_uplink_enabled(bool);
void query_webrtc(void);
void media_sys_query(void);
bool media_sys_set_call_volume(bool human_call);
""",
    "esp_heap_caps.h": """#pragma once
#include <stddef.h>
#define MALLOC_CAP_INTERNAL 1
#define MALLOC_CAP_SPIRAM 2
#define MALLOC_CAP_8BIT 4
void *heap_caps_malloc(size_t, unsigned);
void heap_caps_free(void *);
size_t heap_caps_get_free_size(unsigned);
size_t heap_caps_get_minimum_free_size(unsigned);
size_t heap_caps_get_largest_free_block(unsigned);
""",
    "esp_http_client.h": """#pragma once
#include <stdbool.h>
typedef int esp_err_t;
#define ESP_OK 0
#define ESP_FAIL -1
#define HTTP_EVENT_ON_DATA 1
#define HTTP_EVENT_ON_CONNECTED 2
#define HTTP_EVENT_HEADERS_SENT 3
#define HTTP_EVENT_ON_STATUS_CODE 4
#define HTTP_EVENT_ON_HEADERS_COMPLETE 5
#define HTTP_EVENT_ON_FINISH 6
#define HTTP_EVENT_ON_HEADER 7
#define HTTP_EVENT_ERROR 8
#define HTTP_EVENT_DISCONNECTED 9
#define HTTP_METHOD_POST 1
typedef struct test_http *esp_http_client_handle_t;
typedef struct { esp_http_client_handle_t client; void *user_data; int event_id; const char *data; int data_len; const char *header_key,*header_value; } esp_http_client_event_t;
typedef struct { const char *url; int method,timeout_ms,buffer_size,buffer_size_tx; esp_err_t (*event_handler)(esp_http_client_event_t *); void *user_data; bool disable_auto_redirect,keep_alive_enable; esp_err_t (*crt_bundle_attach)(void *); } esp_http_client_config_t;
esp_http_client_handle_t esp_http_client_init(const esp_http_client_config_t *);
int esp_http_client_get_socket(esp_http_client_handle_t);
int esp_http_client_set_header(esp_http_client_handle_t,const char *,const char *);
int esp_http_client_set_post_field(esp_http_client_handle_t,const char *,int);
int esp_http_client_perform(esp_http_client_handle_t);
int esp_http_client_get_status_code(esp_http_client_handle_t);
bool esp_http_client_is_complete_data_received(esp_http_client_handle_t);
bool esp_http_client_is_persistent_connection(esp_http_client_handle_t);
int esp_http_client_get_errno(esp_http_client_handle_t);
esp_err_t esp_http_client_get_and_clear_last_tls_error(esp_http_client_handle_t,int *,int *);
int esp_http_client_cleanup(esp_http_client_handle_t);
int esp_http_client_set_url(esp_http_client_handle_t,const char *);
int esp_http_client_set_timeout_ms(esp_http_client_handle_t,int);
int esp_http_client_set_user_data(esp_http_client_handle_t,void *);
""",
    "esp_crt_bundle.h": "#pragma once\nint esp_crt_bundle_attach(void *);\n",
    "esp_log.h": """#pragma once
#include <stdio.h>
#define ESP_LOG_DEBUG 4
void esp_log_level_set(const char *,int);
void test_log(const char *,...) __attribute__((format(printf,1,2)));
#define ESP_LOGI(tag,...) do { (void)(tag); test_log(__VA_ARGS__); } while(0)
#define ESP_LOGW(tag,...) ESP_LOGI(tag,__VA_ARGS__)
""",
    "esp_wifi.h": """#pragma once
#include <stdint.h>
#include "esp_http_client.h"
typedef struct { int8_t rssi; uint8_t primary; } wifi_ap_record_t;
esp_err_t esp_wifi_sta_get_ap_info(wifi_ap_record_t *);
""",
    "esp_random.h": "#pragma once\n#include <stdint.h>\nuint32_t esp_random(void);\n",
    "esp_timer.h": "#pragma once\n#include <stdint.h>\nint64_t esp_timer_get_time(void);\n",
    "freertos/FreeRTOS.h": """#pragma once
#include <stdint.h>
typedef int portMUX_TYPE;
typedef int StaticTask_t;
typedef uint32_t StackType_t;
typedef void *TaskHandle_t;
#define portMUX_INITIALIZER_UNLOCKED 0
#define portENTER_CRITICAL(p) ((void)(p))
#define portEXIT_CRITICAL(p) ((void)(p))
#define pdMS_TO_TICKS(v) (v)
""",
    "freertos/task.h": """#pragma once
#include "FreeRTOS.h"
TaskHandle_t xTaskCreateStaticPinnedToCore(void (*)(void *), const char *, unsigned, void *, int, StackType_t *, StaticTask_t *, int);
void vTaskDelay(unsigned);
""",
    "stackchan_session_local.h": '#ifndef STACKCHAN_CONTROL_URL\n#define STACKCHAN_CONTROL_URL "http://test.invalid"\n#endif\n#define STACKCHAN_CONTROL_KEY "test-key"\n',
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--http-experiment", action="store_true",
                        help="test the additional standby connection-reuse patch")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="stackchan-interaction-test-") as directory:
        build = Path(directory)
        for name, content in STUBS.items():
            target = build / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
        # Copy the actual module so local firmware includes resolve to our stubs.
        for name in ("stackchan_interaction.c", "stackchan_interaction.h", "task_diagnostics.h"):
            shutil.copyfile(APP / "main" / name, build / name)
        variants = (("http", False, False, False), ("https", False, False, False),
                    ("https", True, False, False), ("http", False, True, False),
                    ("https", True, True, False), ("https", True, True, True))
        if os.environ.get("TLS_DIAGNOSTICS_ONLY"):
            variants = variants[-1:]
        for scheme, motion, diagnostics, tls_diagnostics in variants:
            executable = build / ("interaction-test-" + scheme + ("-motion" if motion else "") + ("-diag" if diagnostics else ""))
            command = shlex.split(os.environ.get("CC", "cc")) + [
                "-std=c11", "-Wall", "-Wextra", "-Werror", f"-I{build}", f"-I{CJSON}",
                f'-DSTACKCHAN_CONTROL_URL="{scheme}://test.invalid"',
                str(HERE / "regression.c"), str(CJSON / "cJSON.c"), "-o", str(executable),
            ]
            if args.http_experiment:
                command.insert(1, "-DTEST_HTTP_EXPERIMENT=1")
            if motion:
                command.insert(1, "-DCONFIG_STACKCHAN_HEAD_MOTION=1")
            if diagnostics:
                command.insert(1, "-DCONFIG_STACKCHAN_NETWORK_DIAGNOSTICS=1")
            if tls_diagnostics:
                command.insert(1, "-DCONFIG_STACKCHAN_TLS_HANDSHAKE_DIAGNOSTICS=1")
            subprocess.run(command, check=True)
            subprocess.run([str(executable)], check=True)


if __name__ == "__main__":
    main()
