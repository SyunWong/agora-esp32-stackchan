#include <assert.h>
#include <setjmp.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include "stackchan_motion.c"

static char test_logs[16384];
void motion_test_log(const char *tag,const char *format,...)
{
    (void)tag;
    size_t used=strlen(test_logs);assert(used+2<sizeof(test_logs));
    va_list args;va_start(args,format);
    int size=vsnprintf(test_logs+used,sizeof(test_logs)-used,format,args);va_end(args);
    assert(size>=0&&(size_t)size+1<sizeof(test_logs)-used);
    strcat(test_logs,"\n");
}
static int64_t now_us, last_pitch_write;
static struct fake_i2c py_dev={0x6f}, axp_dev={0x34};
static uint8_t py_regs[256], axp_regs[256], rx[32];
static size_t rx_count, rx_index;
static int motor_pos[2], motor_min[2], motor_max[2], motor_load, motor_temp, model;
static int pos_writes[2], torque_on[2], torque_off[2], rail_writes, nvs_inits;
static int corruption, feedback_count, inject_feedback_at;
static int wire_requests, positive_waits, zero_waits, buffer_queries;
static int rx_fault_at_feedback, rx_fault_type;
static bool preempt_after_first, request_off_on_preempt, append_after_snapshot;
static int64_t response_delay_us, response_ready_us, preempt_duration_us;
static bool fail_i2c, fail_axp, fail_uart_config, fail_nvs, stuck, moving_forever, check_spacing, request_on_write;
static bool hold_on_write, off_on_limits;
static unsigned stop_delay_ms;
static bool stop_at_settled, in_worker;
static void (*created_worker)(void *);
static void *allocated_stack;
static jmp_buf jump;
static esp_err_t read_output(esp_io_expander_handle_t e,uint32_t *out){*out=e->output;return ESP_OK;}
static struct fake_expander expander={.read_output_reg=read_output};
static esp_io_expander_handle_t expander_ptr=&expander;

static void reset(void)
{
    test_logs[0]=0;
    if(allocated_stack){free(allocated_stack);allocated_stack=NULL;}
    atomic_store(&desired,STACKCHAN_MOTION_HOLD);atomic_store(&completed,UINT32_MAX);atomic_store(&available,false);
    py32=NULL;uart_ready=uart_installed=attempted=false;now_us=last_pitch_write=0;
    memset(py_regs,0,sizeof(py_regs));memset(axp_regs,0,sizeof(axp_regs));py_regs[2]=1;axp_regs[0]=8;
    expander.output=(1u<<2)|(1u<<9);expander.direction=0x1234;rail_writes=nvs_inits=0;
    motor_pos[0]=442;motor_pos[1]=650;motor_min[0]=motor_min[1]=1;motor_max[0]=motor_max[1]=1000;
    memset(pos_writes,0,sizeof(pos_writes));memset(torque_on,0,sizeof(torque_on));memset(torque_off,0,sizeof(torque_off));
    motor_load=0;motor_temp=25;model=1284;corruption=feedback_count=inject_feedback_at=0;
    wire_requests=positive_waits=zero_waits=buffer_queries=rx_fault_at_feedback=rx_fault_type=0;
    preempt_after_first=request_off_on_preempt=append_after_snapshot=false;
    response_delay_us=response_ready_us=0;
    preempt_duration_us=150000;
    fail_i2c=fail_axp=fail_uart_config=fail_nvs=stuck=moving_forever=check_spacing=request_on_write=false;
    hold_on_write=off_on_limits=false;
    stop_at_settled=in_worker=false;stop_delay_ms=0;created_worker=NULL;rx_count=rx_index=0;
}
esp_err_t i2c_master_transmit_receive(i2c_master_dev_handle_t d,const void *reg,size_t n,void *out,size_t size,int timeout)
{
    assert(n==1&&timeout==IO_MS);if(fail_i2c||(fail_axp&&d->address==0x34))return ESP_FAIL;
    memcpy(out,(d->address==0x6f?py_regs:axp_regs)+*(const uint8_t *)reg,size);return ESP_OK;
}
esp_err_t i2c_master_transmit(i2c_master_dev_handle_t d,const void *data,size_t n,int timeout)
{
    assert(d->address==0x6f&&n==2&&timeout==IO_MS);if(fail_i2c)return ESP_FAIL;
    const uint8_t *p=data;assert(p[0]==3||p[0]==5||p[0]==9||p[0]==11||p[0]==19);
    py_regs[p[0]]=p[1];return ESP_OK;
}
esp_err_t i2c_master_bus_add_device(i2c_master_bus_handle_t b,const i2c_device_config_t *c,i2c_master_dev_handle_t *out)
{assert(b);assert(c->device_address==0x6f||c->device_address==0x34);*out=c->device_address==0x6f?&py_dev:&axp_dev;return ESP_OK;}
esp_err_t i2c_master_bus_rm_device(i2c_master_dev_handle_t d){(void)d;return ESP_OK;}
esp_err_t esp_board_manager_get_device_handle(const char *n,void **out){assert(!strcmp(n,"gpio_expander"));*out=&expander_ptr;return ESP_OK;}
esp_err_t esp_board_manager_get_periph_handle(const char *n,void **out){assert(!strcmp(n,"i2c_master"));*out=(void *)1;return ESP_OK;}
esp_err_t esp_io_expander_set_dir(esp_io_expander_handle_t e,uint32_t mask,int dir)
{assert(mask==((1u<<15)|(1u<<1))&&dir==IO_EXPANDER_OUTPUT);e->direction&=~mask;return ESP_OK;}
esp_err_t esp_io_expander_set_level(esp_io_expander_handle_t e,uint32_t mask,int level)
{
    assert(level==1);assert(mask==(rail_writes?1u<<1:1u<<15));++rail_writes;e->output|=mask;return ESP_OK;
}
esp_err_t uart_driver_install(int u,int rx_size,int tx_size,int q,void *p,int f)
{assert(u==1&&rx_size==256&&tx_size==256&&!q&&!p&&!f);return ESP_OK;}
esp_err_t uart_driver_delete(int u){assert(u==1);return ESP_OK;}
esp_err_t uart_param_config(int u,const uart_config_t *c){assert(u==1&&c->baud_rate==1000000);return fail_uart_config?ESP_FAIL:ESP_OK;}
esp_err_t uart_set_pin(int u,int tx,int r,int rt,int ct){assert(u==1&&tx==6&&r==7&&rt==-1&&ct==-1);return ESP_OK;}
esp_err_t uart_set_rx_full_threshold(int u,int n){assert(u==1&&n==1);return ESP_OK;}
esp_err_t uart_set_rx_timeout(int u,int n){assert(u==1&&n==2);return ESP_OK;}
esp_err_t uart_flush_input(int u){assert(u==1);rx_count=rx_index=0;return ESP_OK;}
static void word(uint8_t *p,int value){p[0]=value>>8;p[1]=value;}
int uart_write_bytes(int u,const void *bytes,size_t size)
{
    ++wire_requests;
    assert(u==1);const uint8_t *p=bytes;assert(size==p[3]+4u&&p[0]==255&&p[1]==255&&p[2]>=1&&p[2]<=2);
    unsigned sum=0;for(size_t i=2;i<size;++i)sum+=p[i];assert((sum&255)==255);
    unsigned axis=p[2]-1;uint8_t data[15]={0};size_t count=0;
    if(p[4]==2){
        count=p[6];assert(count<=15);
        if(p[5]==56){
            ++feedback_count;word(data,motor_pos[axis]);word(data+4,motor_load);data[7]=motor_temp;data[10]=moving_forever;
            if(inject_feedback_at&&feedback_count>=inject_feedback_at)data[7]=61;
        }else if(p[5]==3)word(data,model);
        else if(p[5]==9){word(data,motor_min[axis]);word(data+2,motor_max[axis]);if(off_on_limits)stackchan_motion_request(STACKCHAN_MOTION_OFF);}
        else assert(false);
    }else{
        assert(p[4]==3); // Test fails on any EEPROM write or other instruction.
        if(p[5]==40){assert(size==8);if(p[6]){assert(pos_writes[axis]);++torque_on[axis];}else ++torque_off[axis];}
        else{
            assert(p[5]==42&&size==13&&motion_word(p+8)==100&&motion_word(p+10)==40);
            int target=motion_word(p+6);
            if(!pos_writes[axis])assert(target==motor_pos[axis]); // Seed current position before torque.
            if(axis==0)assert(target==motor_pos[0]); // Never add yaw/shake targets.
            if(axis==1&&pos_writes[axis]){
                if(check_spacing)assert(now_us-last_pitch_write>=100000);
                last_pitch_write=now_us;
                if(hold_on_write)stackchan_motion_request(STACKCHAN_MOTION_HOLD);
                if(request_on_write)stackchan_motion_request((atomic_load(&desired)&3u)==STACKCHAN_MOTION_REST?STACKCHAN_MOTION_ATTENTIVE:STACKCHAN_MOTION_REST);
            }
            ++pos_writes[axis];if(!stuck)motor_pos[axis]=target;
        }
    }
    rx[0]=rx[1]=255;rx[2]=p[2];rx[3]=count+2;rx[4]=0;memcpy(rx+5,data,count);
    sum=rx[2]+rx[3];for(size_t i=0;i<count;++i)sum+=data[i];rx[count+5]=(uint8_t)~sum;rx_count=count+6;
    int fault=corruption;
    if(p[4]==2&&p[5]==56&&feedback_count==rx_fault_at_feedback){
        fault=rx_fault_type;preempt_after_first=true;
    }
    if(fault==1)--rx_count;
    if(fault==2)rx[2]=3;
    if(fault==3)rx[rx_count-1]^=1;
    if(fault==4)rx[4]=1;
    if(fault==5)rx[3]=255;
    if(fault==6)rx_count=1;
    if(fault==7){memset(rx,0,sizeof(rx));rx_count=sizeof(rx);}
    response_ready_us=now_us+response_delay_us;
    return (int)size;
}
esp_err_t uart_wait_tx_done(int u,int ticks){assert(u==1&&ticks==pdMS_TO_TICKS(100));return ESP_OK;}
int uart_read_bytes(int u,void *out,size_t n,unsigned ticks)
{
    assert(u==1&&n==1);
    if(ticks){++positive_waits;assert(ticks==1);}else ++zero_waits;
    int64_t wait_us=ticks*(1000000/configTICK_RATE_HZ);
    if(now_us<response_ready_us){
        int64_t remaining=response_ready_us-now_us;
        now_us+=remaining<wait_us?remaining:wait_us;
        if(now_us<response_ready_us)return 0;
        wait_us=0;
    }
    if(rx_index<rx_count){
        *(uint8_t*)out=rx[rx_index++];
        if(preempt_after_first&&rx_index==1){
            preempt_after_first=false;now_us+=preempt_duration_us;
            if(request_off_on_preempt)stackchan_motion_request(STACKCHAN_MOTION_OFF);
        }
        if(append_after_snapshot&&buffer_queries&&zero_waits==1){++rx_count;append_after_snapshot=false;}
        return 1;
    }
    now_us+=wait_us;return 0;
}
esp_err_t uart_get_buffered_data_len(int u,size_t *out)
{assert(u==1);++buffer_queries;*out=now_us>=response_ready_us?rx_count-rx_index:0;return ESP_OK;}
int64_t esp_timer_get_time(void){return now_us;}
void *heap_caps_malloc(size_t n,unsigned flags){assert(n==4096&&flags==(MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT));allocated_stack=malloc(n);return allocated_stack;}
void heap_caps_free(void *p){assert(p==allocated_stack);free(p);allocated_stack=NULL;}
TaskHandle_t xTaskCreateStaticPinnedToCore(void (*fn)(void *),const char *n,unsigned size,void *arg,int prio,StackType_t *stack,StaticTask_t *tcb,int core)
{(void)n;(void)tcb;assert(size==4096&&!arg&&prio==1&&core==0&&(void*)stack==allocated_stack);created_worker=fn;return (void*)1;}
void vTaskDelay(unsigned ticks)
{
    now_us+=ticks*(1000000/configTICK_RATE_HZ);
    if(in_worker){
        if(stop_delay_ms&&now_us>=stop_delay_ms*1000LL)stackchan_motion_request(STACKCHAN_MOTION_OFF);
        if(stop_at_settled&&stackchan_motion_settled())longjmp(jump,2);
        assert(now_us<60000000);
    }
}
void vTaskSuspend(TaskHandle_t t){assert(!t);longjmp(jump,1);}
esp_err_t nvs_flash_init(void){++nvs_inits;return fail_nvs?ESP_FAIL:ESP_OK;}
esp_err_t nvs_open(const char *n,int mode,nvs_handle_t *out){assert(!strcmp(n,"servo")&&mode==NVS_READONLY);*out=1;return ESP_OK;}
esp_err_t nvs_get_i32(nvs_handle_t h,const char *key,int32_t *value)
{assert(h==1);assert(!strcmp(key,"zero_pos_1")||!strcmp(key,"zero_pos_2"));*value=!strcmp(key,"zero_pos_1")?442:613;return ESP_OK;}
void nvs_close(nvs_handle_t h){assert(h==1);}
static int run_worker(void)
{
    assert(created_worker);in_worker=true;int ended=setjmp(jump);
    if(!ended)created_worker(NULL);
    in_worker=false;return ended;
}
static void test_packets(void)
{
    reset();uart_ready=true;uint8_t out[15];
    for(int n=1;n<=5;++n){corruption=n;assert(!servo_read(1,56,out,15));}
    assert(strstr(test_logs,"Servo RX rejected id=1 op=2 reg=56 count=15"));
    assert(strstr(test_logs,"got=20 expected=21")&&strstr(test_logs,"status=1"));
    corruption=0;assert(servo_read(1,56,out,15)&&motion_word(out)==442);
    uint8_t frame[13],count=2;assert(motion_packet(frame,1,2,56,&count,1)==8);
    assert(!memcmp(frame,(uint8_t[]){255,255,1,4,2,56,2,190},8));
    assert(!motion_start_valid(1,650,613,0,0));assert(!motion_start_valid(1,650,613,650,1000));
    assert(!motion_start_valid(1,600,613,1,1000));assert(motion_start_valid(1,650,613,1,1000));
    assert(motion_start_valid(0,441,442,20,1003)); // Actual calibrated robot readback.
    assert(motion_start_valid(0,441,442,20,1023));
    assert(!motion_start_valid(0,441,442,20,1024));
    assert(!motion_start_valid(0,441,442,0,0));
    assert(!motion_start_valid(0,441,442,500,400));
    assert(!motion_start_valid(0,1001,442,20,1023));
    assert(!motion_start_valid(1,1001,800,20,1023));
    assert(!motion_start_valid(1,650,613,20,660)); // Attentive target 661 outside EEPROM.
    assert(!motion_start_valid(1,650,613,630,1023)); // Rest target 629 outside EEPROM.
    assert(!motion_calibration_valid(99,613));assert(motion_step(630,629)==629);
}
static void test_response_deadline_and_buffered_completion(void)
{
    uint8_t out[15];
    assert(pdMS_TO_TICKS(5)==0&&pdMS_TO_TICKS(100)==10); // Actual firmware tick rate.
    reset();uart_ready=true;response_delay_us=25000;
    assert(servo_read(2,56,out,sizeof(out))&&motion_word(out)==650);
    assert(now_us==25000&&positive_waits>=3&&!zero_waits&&!buffer_queries&&wire_requests==1);

    // Read only FF, then lose CPU for 150ms while the remaining frame queues.
    reset();uart_ready=true;preempt_after_first=true;
    assert(servo_read(2,56,out,sizeof(out))&&motion_word(out)==650);
    assert(now_us==150000&&wire_requests==1&&positive_waits==1&&zero_waits==20&&buffer_queries==1);
    assert(strstr(test_logs,"elapsed_ms=150 buffered=20 supplemented=20"));

    // If only FF was received, status is unknown and power protection must not
    // treat the zero-initialized status slot as a confirmed healthy servo.
    reset();uart_ready=true;corruption=6;
    assert(!servo_read(2,56,out,sizeof(out)));
    assert(now_us==100000&&wire_requests==1&&positive_waits==11&&!zero_waits&&buffer_queries==1);
    assert(strstr(test_logs,"got=1 expected=21 status_received=0 status=0"));
    assert(strstr(test_logs,"elapsed_ms=100 buffered=0 supplemented=0"));

    // No waiting for a response arriving beyond the original 100ms budget.
    reset();uart_ready=true;response_delay_us=100001;
    assert(!servo_read(2,56,out,sizeof(out))&&now_us==100000&&wire_requests==1&&!zero_waits);

    // Supplementation never converts an invalid frame into a successful read.
    for(int mode=1;mode<=5;++mode){
        reset();uart_ready=true;corruption=mode;preempt_after_first=true;
        assert(!servo_read(2,56,out,sizeof(out))&&wire_requests==1&&buffer_queries==1);
        assert(now_us==150000&&zero_waits<=20);
        if(mode==4)assert(strstr(test_logs,"status_received=1 status=1"));
    }

    // Even noise or newly arriving bytes cannot expand the one-snapshot budget.
    reset();uart_ready=true;corruption=7;preempt_after_first=true;
    assert(!servo_read(2,56,out,sizeof(out))&&zero_waits==21&&buffer_queries==1&&wire_requests==1);
    reset();uart_ready=true;corruption=1;preempt_after_first=append_after_snapshot=true;
    assert(!servo_read(2,56,out,sizeof(out))&&zero_waits==19&&rx_index==20&&rx_count==21);
    assert(wire_requests==1&&buffer_queries==1&&now_us==150000);

    // The same short-read recovery during active motion is safe only after
    // complete validation; incomplete/status/ID/checksum failures stop targets.
    for(int mode=0;mode<=6;++mode){
        reset();assert(stackchan_motion_init()==ESP_OK);
        stackchan_motion_request(STACKCHAN_MOTION_REST);stop_at_settled=true;
        rx_fault_at_feedback=4;rx_fault_type=mode;
        int result=run_worker();
        if(!mode){assert(result==2&&motor_pos[1]==629);}
        else{
            assert(result==1&&stackchan_motion_settled()&&!(py_regs[5]&1));
            assert(pos_writes[1]==1&&strstr(test_logs,"stage=active_feedback servo=2"));
        }
    }
    reset();assert(stackchan_motion_init()==ESP_OK);
    stackchan_motion_request(STACKCHAN_MOTION_REST);rx_fault_at_feedback=4;request_off_on_preempt=true;
    assert(run_worker()==1&&pos_writes[1]==1&&!(py_regs[5]&1));

    // A long scheduler pause must not allow a target after the original pose
    // deadline. The first active iteration establishes that existing deadline.
    reset();assert(stackchan_motion_init()==ESP_OK);
    stackchan_motion_request(STACKCHAN_MOTION_REST);rx_fault_at_feedback=6;preempt_duration_us=21000000;
    assert(run_worker()==1&&pos_writes[1]==2&&!(py_regs[5]&1));
    assert(strstr(test_logs,"stage=pose_timeout servo=2"));
}
static void test_power_and_requests(void)
{
    reset();fail_nvs=true;assert(stackchan_motion_init()!=ESP_OK&&nvs_inits==1&&!rail_writes&&!py32);
    reset();axp_regs[0]=0x20;axp_regs[0x36]=0x3f;axp_regs[0x37]=0xff;
    assert(stackchan_motion_init()!=ESP_OK&&!rail_writes&&!(py_regs[5]&1)&&stackchan_motion_settled());
    reset();fail_i2c=true;assert(stackchan_motion_init()!=ESP_OK&&!rail_writes&&stackchan_motion_settled());
    reset();fail_axp=true;assert(stackchan_motion_init()!=ESP_OK&&!rail_writes&&stackchan_motion_settled());
    reset();fail_uart_config=true;assert(stackchan_motion_init()!=ESP_OK&&!(py_regs[5]&1));
    assert(!torque_on[0]&&!torque_on[1]&&!torque_off[0]&&!torque_off[1]);
    reset();assert(stackchan_motion_init()==ESP_OK);assert(rail_writes==2);
    assert(expander.output==((1u<<2)|(1u<<9)|(1u<<15)|(1u<<1)));
    assert(expander.direction==(0x1234u&~((1u<<15)|(1u<<1))));
    stackchan_motion_request(STACKCHAN_MOTION_REST);unsigned ticket=atomic_load(&desired);
    assert(!stackchan_motion_settled());stackchan_motion_request(STACKCHAN_MOTION_REST);assert(atomic_load(&desired)==ticket);
    atomic_store(&completed,ticket);assert(stackchan_motion_settled());
    stackchan_motion_request(STACKCHAN_MOTION_ATTENTIVE);assert(!stackchan_motion_settled());
    stackchan_motion_request(STACKCHAN_MOTION_OFF);ticket=atomic_load(&desired);
    stackchan_motion_request(STACKCHAN_MOTION_ATTENTIVE);assert(atomic_load(&desired)==ticket);
    assert(run_worker()==1&&!torque_on[0]&&!torque_on[1]&&!(py_regs[5]&1)&&stackchan_motion_settled());
}
static void test_off_before_servo_takeover(void)
{
    const unsigned delays[] = {0,500,1450,1500};
    for (unsigned i=0;i<sizeof(delays)/sizeof(delays[0]);++i) {
        reset();assert(stackchan_motion_init()==ESP_OK);
        assert(created_worker&&allocated_stack&&(py_regs[5]&1)&&rail_writes==2);
        uint32_t shared_rails=expander.output;
        if (delays[i]) stop_delay_ms=delays[i];
        else stackchan_motion_request(STACKCHAN_MOTION_OFF);
        assert(run_worker()==1&&stackchan_motion_settled()&&!(py_regs[5]&1));
        assert(!pos_writes[0]&&!pos_writes[1]&&!torque_on[0]&&!torque_on[1]&&!feedback_count);
        assert(expander.output==shared_rails&&rail_writes==2);
        const char *confirmed=strstr(test_logs,"Motor power shutdown confirmed vm_en=0");
        assert(confirmed&&!strstr(confirmed+1,"Motor power shutdown confirmed"));
        stackchan_motion_request(STACKCHAN_MOTION_ATTENTIVE);
        assert((atomic_load(&desired)&3u)==STACKCHAN_MOTION_OFF);
    }
    reset();assert(stackchan_motion_init()==ESP_OK);fail_i2c=true;
    stackchan_motion_request(STACKCHAN_MOTION_OFF);assert(run_worker()==1);
    assert(!strstr(test_logs,"Motor power shutdown confirmed"));
    assert(strstr(test_logs,"VM_EN shutdown could not be confirmed"));
    assert(!pos_writes[0]&&!pos_writes[1]&&!torque_on[0]&&!torque_on[1]);
}

static void test_success_and_failures(void)
{
    reset();motor_pos[0]=441;motor_min[0]=20;motor_max[0]=1003;
    assert(stackchan_motion_init()==ESP_OK);stackchan_motion_request(STACKCHAN_MOTION_REST);stop_at_settled=true;check_spacing=true;
    assert(run_worker()==2&&motor_pos[1]==629&&motor_pos[0]==441&&pos_writes[0]==1&&torque_on[0]==1&&torque_on[1]==1);
    assert(strstr(test_logs,"Motion settled pose=0 servo=2 target=629 position=629"));
    reset();assert(stackchan_motion_init()==ESP_OK);stackchan_motion_request(STACKCHAN_MOTION_REST);stop_delay_ms=4000;
    assert(run_worker()==1);
    const char *settled=strstr(test_logs,"Motion settled");
    assert(settled&&!strstr(settled+1,"Motion settled")&&strstr(test_logs,"Motion disabled: requested OFF"));
    reset();assert(stackchan_motion_init()==ESP_OK);stackchan_motion_request(STACKCHAN_MOTION_REST);
    stop_at_settled=hold_on_write=true;check_spacing=true;
    assert(run_worker()==2&&pos_writes[1]==2&&motor_pos[1]==648); // HOLD cancels remaining slew.
    reset();assert(stackchan_motion_init()==ESP_OK);stackchan_motion_request(STACKCHAN_MOTION_REST);off_on_limits=true;
    assert(run_worker()==1&&!torque_on[0]&&!torque_on[1]&&!(py_regs[5]&1));
    for(int mode=0;mode<6;++mode){
        reset();assert(stackchan_motion_init()==ESP_OK);stackchan_motion_request(STACKCHAN_MOTION_ATTENTIVE);
        if(mode==0)model=1;
        if(mode==1)motor_min[1]=motor_max[1]=0;
        if(mode==2)motor_temp=61;
        if(mode==3)motor_load=651;
        if(mode==4){stuck=true;motor_pos[1]=629;}
        if(mode==5)moving_forever=true;
        assert(run_worker()==1&&stackchan_motion_settled()&&!(py_regs[5]&1));
        const char *stages[]={"stage=model servo=1","stage=limits servo=2","stage=startup_feedback servo=1", "stage=startup_feedback servo=1", "stage=stall servo=2", "stage=pose_timeout servo=2"};
        assert(strstr(test_logs,stages[mode]));
        if(mode<4)assert(!torque_on[0]&&!torque_on[1]);
        if(mode==4)assert(now_us<10000000); // Stalled feedback shuts off before broad timeout.
        if(mode==5)assert(now_us>=20000000&&now_us<25000000);
    }
    reset();assert(stackchan_motion_init()==ESP_OK);stackchan_motion_request(STACKCHAN_MOTION_REST);stop_delay_ms=500;
    assert(run_worker()==1&&!torque_on[0]&&!torque_on[1]&&!(py_regs[5]&1));
    reset();assert(stackchan_motion_init()==ESP_OK);stackchan_motion_request(STACKCHAN_MOTION_REST);
    check_spacing=request_on_write=true;stop_delay_ms=4000;
    assert(run_worker()==1&&pos_writes[1]>5&&!(py_regs[5]&1));
    reset();assert(stackchan_motion_init()==ESP_OK);stackchan_motion_request(STACKCHAN_MOTION_REST);inject_feedback_at=10;
    assert(run_worker()==1&&torque_on[0]==1&&!(py_regs[5]&1));
}
int main(void)
{
    test_packets();test_response_deadline_and_buffered_completion();test_power_and_requests();test_off_before_servo_takeover();test_success_and_failures();reset();
    puts("PASS motion: 100Hz nonzero UART wait, same-request bounded queued completion/no retransmit, unknown status, deadline/cancellation and invalid-frame cutoff; read-only calibration, guarded power/cache preservation, startup seed/limits/model, slew/OFF, temperature/load/stall/timeout fail-safe");
}
