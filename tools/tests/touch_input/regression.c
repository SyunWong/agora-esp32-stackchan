#include <assert.h>
#include <string.h>
#include <stdio.h>
#include STACKCHAN_TOUCH_SOURCE
static int sample_count, sample_error, sample_x=100, sample_y=100, init_calls;
static dev_lcd_touch_handles_t h={(void*)1,0};
const char *esp_err_to_name(esp_err_t e) { (void)e; return "test"; }
esp_err_t esp_board_manager_init_device_by_name(const char*s) { assert(!strcmp(s,"lcd_touch")); ++init_calls; return ESP_OK; }
esp_err_t esp_board_manager_get_device_handle(const char*s,void**p) { (void)s; *p=&h; return ESP_OK; }
esp_err_t esp_board_manager_deinit_device_by_name(const char*s) { (void)s; return ESP_OK; }
esp_err_t esp_lcd_touch_read_data(esp_lcd_touch_handle_t t) { assert(t); return sample_error; }
esp_err_t esp_lcd_touch_get_data(esp_lcd_touch_handle_t t,esp_lcd_touch_point_data_t*p,uint8_t*n,uint8_t m) { (void)t; assert(m==2); *n=sample_count; p[0].x=sample_x; p[0].y=sample_y; return ESP_OK; }
static void reset(void) { discard_gesture(); polled=false; cooldown=false; error_reported=false; poll_interval=POLL_MS; sample_count=0; sample_error=0; sample_x=sample_y=100; }
static bool tick(uint32_t t,int n) { sample_count=n; return stackchan_touch_take_tap(t); }
static void arm(uint32_t t) { assert(!tick(t,0)); assert(!tick(t+40,0)); assert(!tick(t+80,0)); }
int main(void) {
 assert(stackchan_touch_init()==ESP_OK); assert(stackchan_touch_init()==ESP_OK); assert(init_calls==1);
 reset(); for(int t=0;t<=300;t+=20) assert(!tick(t,1)); for(int t=320;t<=440;t+=20) assert(!tick(t,0));
 assert(!tick(460,1)); assert(!tick(500,1)); assert(!tick(520,0)); assert(tick(560,0)); assert(!tick(580,0));
 for(int t=600;t<=840;t+=20) assert(!tick(t,(t<720))); // cooldown suppresses second tap
 reset(); arm(0); assert(!tick(100,1)); assert(!tick(140,0)); assert(!tick(160,1)); assert(!tick(180,0)); assert(!tick(200,0)); assert(tick(220,0)); // release bounce gives exactly one tap
 reset(); arm(0); assert(!tick(100,1)); sample_x=150; assert(!tick(140,1)); assert(!tick(180,0)); assert(!tick(220,0)); // swipe
 reset(); arm(0); assert(!tick(100,1)); assert(!tick(140,2)); assert(!tick(180,0)); assert(!tick(220,0)); // multi-touch
 reset(); arm(0); for(int t=100;t<=1400;t+=20) assert(!tick(t,1)); for(int t=1420;t<=1580;t+=20) assert(!tick(t,0)); // long hold
 reset(); arm(0); assert(!tick(100,1)); assert(!tick(1000,0)); assert(!tick(1040,0)); assert(!tick(1080,0)); // blocked loop discards
 reset(); arm(0); assert(!tick(100,1)); sample_error=ESP_FAIL; assert(!tick(140,0)); sample_error=0; assert(!tick(180,0)); assert(!tick(1140,0)); assert(!tick(1220,0)); assert(!tick(1240,1)); assert(!tick(1280,0)); assert(tick(1320,0)); // read error cannot manufacture release
 reset(); uint32_t t=UINT32_MAX-150; arm(t); assert(!tick(t+100,1)); assert(!tick(t+140,0)); assert(tick(t+180,0)); // timer wrap
 puts("PASS: init ownership, startup hold, release debounce, cooldown, swipe, multitouch, long hold, stalled loop, I2C error recovery, timer wrap");
}
