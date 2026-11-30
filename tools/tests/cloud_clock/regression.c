#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include "time_source.c"

static unsigned init_calls, wait_calls, last_wait, face_ticks, delay_calls;
static int init_error = ESP_FAIL, wait_error = ESP_ERR_TIMEOUT;
static bool online, gate = true, booting;
static bool wifi_error;
static unsigned online_after = 2, connect_calls;
static int64_t now_us;
static time_t wall_time = 1790000000; // Plausible build time must not bypass SNTP.

int esp_netif_sntp_init(const esp_sntp_config_t *cfg)
{
    (void)cfg; ++init_calls;
    // First initialization fails transiently; the next one must retry.
    if (init_error) { int result=init_error; init_error=ESP_OK; return result; }
    return ESP_OK;
}
int esp_netif_sntp_sync_wait(unsigned ticks)
{
    ++wait_calls; last_wait=ticks;
    if (booting && strncmp(STACKCHAN_CONTROL_URL,"https://",8)==0) {
        assert(!gate && online);
        if (wait_calls >= 3) { wall_time=1795000000; return ESP_OK; }
    }
    return wait_error;
}
static time_t test_time(time_t *result) { if(result) *result=wall_time; return wall_time; }
static int64_t esp_timer_get_time(void) { return now_us; }
static void webrtc_set_uplink_enabled(bool enabled) { assert(!enabled); gate=enabled; }
static void show_status(const char *status)
{
    assert(!strcmp(status,"WIFI") || !strcmp(status,"SYNCING TIME") || !strcmp(status,"ERROR"));
    if (!strcmp(status,"ERROR")) wifi_error=true;
}
static void connect_wifi(void)
{
    ++connect_calls;
    if (strncmp(STACKCHAN_CONTROL_URL,"https://",8)==0) assert(!gate);
}
static void vTaskDelay(unsigned ms)
{
    now_us += ms*1000; ++delay_calls;
    assert(delay_calls < (online_after ? online_after + 20 : 320));
    if (strncmp(STACKCHAN_CONTROL_URL,"https://",8)==0) assert(!gate);
    if(online_after && delay_calls==online_after) online=true;
}
#define CONFIG_STACKCHAN_INTERACTIVE_AI 1
#define SHOW_STATUS(status) show_status(status)
#define TICK_STATUS() (++face_ticks)
#define time test_time
#include "boot_source.c"
#undef time

int main(int argc, char **argv)
{
    assert(argc==2);
    if (!strcmp(argv[1],"late")) online_after=650; // Hotspot returns after 65 seconds.
    if (!strcmp(argv[1],"timeout")) online_after=0;
    booting=true;
    boot_clock();
    assert(connect_calls==1);
    if (!online_after) {
        // Local HTTP retains its 30-second deadline and does not start SNTP.
        assert(strncmp(STACKCHAN_CONTROL_URL,"http://",7)==0);
        assert(wifi_error && delay_calls==300 && face_ticks==300);
        assert(init_calls==0 && wait_calls==0 && gate);
        puts("PASS: LAN Wi-Fi timeout exits at 30 seconds before SNTP");
        return 0;
    }
    assert(!wifi_error && online);
    if(strncmp(STACKCHAN_CONTROL_URL,"https://",8)==0) {
        assert(init_calls==2 && wait_calls==3 && last_wait==100);
        assert(!gate && face_ticks>=online_after+3 && wall_time==1795000000);
    } else {
        // LAN keeps its original bounded attempt; caller retains build fallback.
        assert(init_calls==1 && wait_calls==0 && face_ticks==online_after && gate);
        assert(webrtc_utils_time_sync_init()==ESP_OK && init_calls==2);
        assert(webrtc_utils_wait_for_time_sync(5000)==ESP_ERR_TIMEOUT);
        assert(last_wait==5000);
    }
    booting=false;
    unsigned previous=init_calls;
    assert(webrtc_utils_time_sync_init()==ESP_OK && init_calls==previous);
    wait_error=ESP_ERR_TIMEOUT;
    assert(webrtc_utils_wait_for_time_sync(37)==ESP_ERR_TIMEOUT && last_wait==37);
    wait_error=ESP_FAIL;
    assert(webrtc_utils_wait_for_time_sync(100)==ESP_FAIL && last_wait==100);
    wait_error=ESP_OK;
    assert(webrtc_utils_wait_for_time_sync(0)==ESP_OK && last_wait==0);
    printf("PASS: %s %s Wi-Fi recovery, boot clock policy and SNTP error/timeout propagation\n", STACKCHAN_CONTROL_URL,argv[1]);
}
