#include <assert.h>
#include <stdio.h>
#include <string.h>
#include SOURCE
static int mv=3900,ma=100,reads,writes;
static bool fail, bad_id, disabled;
static uint8_t key_flags;
int esp_board_manager_get_periph_handle(const char *name,void **handle){assert(!strcmp(name,"i2c_master"));*handle=(void*)1;return 0;}
int i2c_master_bus_add_device(void *bus,const i2c_device_config_t *cfg,void **handle){assert(bus==(void*)1);*handle=(void*)(intptr_t)cfg->device_address;return 0;}
int i2c_master_bus_rm_device(void *dev){(void)dev;return 0;}
int i2c_master_transmit_receive(void *dev,const uint8_t *reg,size_t size,uint8_t *buf,size_t n,int timeout){
 assert(size==1&&timeout==10);++reads;if(fail)return -1;
 if(dev==(void*)0x34){
  assert(n==1);
  switch (*reg) {
   case 3: *buf=0x4a; break;
   case 0x49: *buf=key_flags; break;
   case 0: case 1: case 0x18: *buf=0; break; // Startup diagnostic reads.
   default: assert(0);
  }
  return 0;
 }
 assert(dev==(void*)0x41&&n==2);uint16_t value=0;
 switch(*reg){case 0xff:value=bad_id?0:0x2260;break;case 0xfe:value=0x5449;break;case 0:value=disabled?0:0x4127;break;case 2:value=mv*4/5;break;case 1:value=(uint16_t)(int16_t)(ma*4);break;default:assert(0);}
 buf[0]=value>>8;buf[1]=value;return 0;
}
int i2c_master_transmit(void *dev,const uint8_t *buf,size_t n,int timeout){
 assert(dev==(void*)0x34&&n==2&&timeout==10);assert(buf[0]==0x49&&buf[1]==4);++writes;
 if(fail)return -1;key_flags&=~4;return 0;
}
static void reset(uint32_t now){
 monitor=pmic=NULL;attempted=startup_pending=low_latched=reminded=key_armed=false;
 last_sample=last_key=last_reminder=0;low_samples=recovered_samples=0;memset(&reading,0,sizeof(reading));
 stackchan_battery_init(now);assert(stackchan_battery_tick(now)==BATTERY_NOTICE_STARTUP);
}
int main(void){
 reset(0);assert(reading.valid&&reading.percent==60&&reading.milliamps==100);assert(writes==0);
 int before=reads;assert(stackchan_battery_tick(100)==BATTERY_NOTICE_NONE);assert(reads==before);
 fail=true;stackchan_battery_tick(5000);assert(!reading.valid&&reading.percent==-1);fail=false;
 mv=0;stackchan_battery_tick(10000);assert(!reading.valid);
 mv=5000;stackchan_battery_tick(15000);assert(!reading.valid);
 mv=4200;ma=-100;stackchan_battery_tick(20000);assert(reading.valid&&reading.percent==100&&reading.milliamps==-100);
 disabled=true;stackchan_battery_tick(25000);assert(!reading.valid);disabled=false;
 bad_id=true;reset(0);assert(!reading.valid);bad_id=false;
 mv=3450;ma=100;reset(0);assert(stackchan_battery_tick(5000)==BATTERY_NOTICE_NONE);
 assert(stackchan_battery_tick(10000)==BATTERY_NOTICE_LOW);assert(stackchan_battery_tick(15000)==BATTERY_NOTICE_NONE);
 assert(stackchan_battery_tick(309999)==BATTERY_NOTICE_NONE);assert(stackchan_battery_tick(310000)==BATTERY_NOTICE_LOW);
 ma=-100;assert(stackchan_battery_tick(315000)==BATTERY_NOTICE_NONE);assert(stackchan_battery_tick(320000)==BATTERY_NOTICE_NONE);assert(stackchan_battery_tick(325000)==BATTERY_NOTICE_NONE);assert(!low_latched);
 // A short load sag followed by recovery never triggers a warning.
 mv=3900;ma=100;reset(0);mv=3400;assert(stackchan_battery_tick(5000)==BATTERY_NOTICE_NONE);mv=3900;assert(stackchan_battery_tick(10000)==BATTERY_NOTICE_NONE);
 // Unknown resets consecutive low evidence and cannot produce a warning.
 mv=3400;reset(0);fail=true;assert(stackchan_battery_tick(5000)==BATTERY_NOTICE_NONE);fail=false;assert(stackchan_battery_tick(10000)==BATTERY_NOTICE_NONE);assert(stackchan_battery_tick(15000)==BATTERY_NOTICE_NONE);assert(stackchan_battery_tick(20000)==BATTERY_NOTICE_LOW);
 // Only the long-key W1C bit is acknowledged; short-key/other IRQs are preserved.
 mv=3900;key_flags=0x0c;reset(0);assert(key_flags==8);key_flags=0x0c;
 assert(stackchan_battery_tick(250)==BATTERY_NOTICE_POWER_KEY);assert(key_flags==8);assert(stackchan_battery_tick(500)==BATTERY_NOTICE_NONE);
 key_flags=8;assert(stackchan_battery_tick(750)==BATTERY_NOTICE_NONE);
 // Millisecond wraparound retains the bounded periodic cadence.
 reset(UINT32_MAX-1000);before=reads;assert(stackchan_battery_tick(UINT32_MAX-900)==BATTERY_NOTICE_NONE);assert(reads==before);
 assert(stackchan_battery_tick(4100)==BATTERY_NOTICE_NONE);assert(reading.valid);
 for(int v=2500;v<=4400;v++){int p=estimate(v);assert(p>=0&&p<=100&&p%5==0);if(v>2500)assert(p>=estimate(v-1));}
 puts("PASS battery: invalid/stale data, identity, cadence, charge direction, estimates, low sag filtering, reminder cooldown, key mask, timer wrap; no power writes");
}
