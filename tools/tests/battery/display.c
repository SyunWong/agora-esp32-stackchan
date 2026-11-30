#include <assert.h>
#include SOURCE
static uint16_t pixels[WIDTH*HEIGHT];
static stackchan_battery_notice_t notice;
static stackchan_battery_reading_t value={true,3900,100,60};
static bool dma_fail;
int esp_lcd_new_panel_ili9341(void*a,const esp_lcd_panel_dev_config_t*b,void**c){(void)a;(void)b;(void)c;return 0;}
void xSemaphoreGiveFromISR(void*a,int*b){(void)a;(void)b;}
int xSemaphoreTake(void*a,unsigned b){(void)a;(void)b;return !dma_fail;}
void *xSemaphoreCreateBinaryStatic(void*a){return a;}
int esp_lcd_panel_draw_bitmap(void*a,int x,int y,int right,int bottom,const void*data){
 (void)a;assert(x>=0&&y>=0&&right<=WIDTH&&bottom<=HEIGHT);const uint16_t *source=data;
 for(int row=y;row<bottom;row++)for(int col=x;col<right;col++)pixels[row*WIDTH+col]=wire_color(*source++);
 return 0;
}
const char *esp_err_to_name(int a){(void)a;return "error";}
void *heap_caps_malloc(size_t n,int flags){(void)flags;return malloc(n);}
void heap_caps_free(void*p){free(p);}
int esp_board_device_init(const char*s){(void)s;return 0;}
int esp_board_device_get_handle(const char*s,void**p){(void)s;static dev_display_lcd_handles_t device={(void*)1,(void*)2};*p=&device;return 0;}
int esp_board_device_deinit(const char*s){(void)s;return 0;}
int esp_lcd_panel_io_register_event_callbacks(void*a,const esp_lcd_panel_io_callbacks_t*b,void*c){(void)a;(void)b;(void)c;return 0;}
unsigned esp_random(void){return 0;}
void stackchan_battery_init(uint32_t now){(void)now;notice=BATTERY_NOTICE_STARTUP;}
stackchan_battery_reading_t stackchan_battery_reading(void){return value;}
stackchan_battery_notice_t stackchan_battery_tick(uint32_t now){(void)now;stackchan_battery_notice_t n=notice;notice=BATTERY_NOTICE_NONE;return n;}
static void save(const char*dir,const char*name){
 char path[1024];snprintf(path,sizeof(path),"%s/%s.ppm",dir,name);FILE*f=fopen(path,"wb");assert(f);fprintf(f,"P6\n320 240\n255\n");
 for(int i=0;i<WIDTH*HEIGHT;i++){uint16_t p=pixels[i];uint8_t rgb[]={(p>>11)*255/31,((p>>5)&63)*255/63,(p&31)*255/31};fwrite(rgb,1,3,f);}fclose(f);
}
int main(int argc,char**argv){
 assert(argc==2);assert(stackchan_status_init()==0);stackchan_status_show("READY");uint16_t face[WIDTH*HEIGHT];memcpy(face,pixels,sizeof(face));
 stackchan_status_battery_start(100);assert(battery_visible);save(argv[1],"startup-battery");
 stackchan_status_show("WIFI");stackchan_status_show("READY");stackchan_status_tick(2099);assert(battery_visible);
 stackchan_status_tick(2100);assert(!battery_visible);assert(!memcmp(face,pixels,sizeof(face)));save(argv[1],"restored-face");
 value=(stackchan_battery_reading_t){true,3450,100,5};notice=BATTERY_NOTICE_LOW;stackchan_status_tick(4000);save(argv[1],"low-battery");
 stackchan_status_show("RINGING");stackchan_status_tick(6000);assert(!battery_visible);assert(!strcmp(previous_label,"RINGING"));
 value.valid=false;notice=BATTERY_NOTICE_POWER_KEY;stackchan_status_tick(UINT32_MAX-1000);save(argv[1],"unknown-battery");
 stackchan_status_tick(500);assert(battery_visible);stackchan_status_tick(1000);assert(!battery_visible);
 dma_fail=true;notice=BATTERY_NOTICE_LOW;uint16_t *original_strip=strip;stackchan_status_tick(3000);assert(!ready&&strip==original_strip);
 // Failed DMA ownership is intentionally retained until reset. Free only in this mock process.
 free(strip);strip=NULL;
 puts("PASS display: 2s timeout, latest deferred state, pixel-identical face restoration, wraparound, unknown reading, DMA fault retained buffer");
}
