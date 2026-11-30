#include <assert.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <sys/time.h>
#include <stdarg.h>
static time_t test_time(time_t *out);
static int test_settimeofday(const struct timeval *value, void *unused);
#define time test_time
#define settimeofday test_settimeofday
#include "stackchan_interaction.c"
#undef time
#undef settimeofday

#define CID "11111111111111111111111111111111"
#define AID "22222222222222222222222222222222"
#define OTHER "33333333333333333333333333333333"
#define NULL_CALL "{\"call\":null}"
#define CALL_JSON(s,r) "{\"call\":{\"id\":\"" CID "\",\"state\":\"" s "\",\"reason\":\"" r "\"}}"
#define GRANT(kind,id) "{\"session_id\":\"" id "\",\"server_time\":1790000000,\"expires_at\":1790000600,\"whip_url\":\"https://ap-webrtc-whip.ap.sd-rtn.com/pub/stackchan-" kind "-random?stringuid=20001&duplex=true\",\"whip_token\":\"test-bearer\"}"
#define READY "{\"call\":{\"id\":\"" CID "\",\"state\":\"connecting\",\"reason\":\"\"},\"grant\":" GRANT("human",CID) "}"
#define STOPPED "{\"state\":\"stopped\"}"
#define SERVICE_UNAVAILABLE "{\"error\":\"service_unavailable\"}"

typedef struct { const char *path, *body_contains, *reply; int status; void (*hook)(void); } reply_t;
static reply_t replies[32];
static int reply_count, reply_index, starts, stops, ready_requests, ai_heartbeats;
static bool online = true, connected, restart, gate;
static bool rtc_running, afe_human, afe_selected, afe_modes[8];
static unsigned afe_mode_count;
static bool volume_human, volume_selected, volume_error;
static int64_t now_us;
static time_t wall_time;
static char operations[512];
static unsigned http_created, http_destroyed;
static int http_transport_error;
static unsigned http_performed, http_diagnostics;
static int http_last_timeout, http_errno, http_tls_error, http_mbed_error, http_cert_flags;
static int64_t http_elapsed_us;
static bool http_emit_connected;
static bool http_no_finish, http_incomplete, http_nonpersistent, http_error_event, http_disconnected;
static int http_reply_bytes;
static unsigned socket_queries, socket_sets, socket_reads;
static int socket_last_fd, socket_set_error, socket_read_error, socket_readback, log_errno;
static bool socket_missing, socket_short_readback;
static char last_log[512];
static StackType_t *test_task_stack;
#ifdef CONFIG_STACKCHAN_NETWORK_DIAGNOSTICS
static char trace_logs[16384];
static unsigned trace_log_count, tls_log_enables, wifi_checks;
static bool http_stage_events, wifi_unavailable;
#endif
#ifdef CONFIG_STACKCHAN_HEAD_MOTION
static stackchan_motion_pose_t motion_pose;
static bool motion_ready, motion_available;
static unsigned motion_changes;
esp_err_t stackchan_motion_init(void) { return ESP_OK; }
void stackchan_motion_request(stackchan_motion_pose_t pose)
{
    if (pose == motion_pose) return;
    motion_pose = pose;
    ++motion_changes;
    motion_ready = pose == STACKCHAN_MOTION_HOLD || pose == STACKCHAN_MOTION_OFF;
}
bool stackchan_motion_settled(void) { return !motion_available || motion_ready; }
#endif
struct test_http { esp_http_client_config_t cfg; char url[192], body[300]; int status, socket_fd; };
static void record(char ch) { size_t n = strlen(operations); assert(n+1 < sizeof(operations)); operations[n] = ch; operations[n+1] = 0; }

static void expect_reply(const char *path, const char *contains, const char *json, int status, void (*hook)(void))
{ assert(reply_count < 32); replies[reply_count++] = (reply_t){path, contains, json, status, hook}; }
static void poll_reply(const char *json) { expect_reply("/device/poll", NULL, json, 200, NULL); }
static void assert_consumed(void) { assert(reply_count == reply_index); }
static void reset(void)
{
    close_control();
    http_created = http_destroyed = 0; http_transport_error = 0;
    http_performed = http_diagnostics = 0;
    http_last_timeout = http_errno = http_tls_error = http_mbed_error = http_cert_flags = 0;
    http_elapsed_us = 0; http_emit_connected = false; last_log[0] = 0;
    http_no_finish=http_incomplete=http_nonpersistent=http_error_event=http_disconnected=false;
    http_reply_bytes=-1;
    socket_queries=socket_sets=socket_reads=0;socket_last_fd=-1;
    socket_set_error=socket_read_error=log_errno=0;socket_readback=1;
    socket_missing=socket_short_readback=false;
    reply_count = reply_index = starts = stops = ready_requests = ai_heartbeats = 0;
    online = true; connected = restart = gate = false; now_us = 1000000; wall_time = 1790000000;
    rtc_running = afe_human = afe_selected = false; afe_mode_count = 0;
    volume_human = volume_selected = volume_error = false;
    operations[0] = 0; pending_command = COMMAND_NONE;
    atomic_store(&phase, IDLE); atomic_store(&generation, 0);
    atomic_store(&shutting_down, false); atomic_store(&quiescent, true);
#ifdef CONFIG_STACKCHAN_NETWORK_DIAGNOSTICS
    trace_request=trace_handle=trace_connection=trace_current_connection=0;
    trace_had_success=trace_recovering=false;
    trace_logs[0]=0;trace_log_count=tls_log_enables=wifi_checks=0;
    http_stage_events=wifi_unavailable=false;
#endif
#ifdef CONFIG_STACKCHAN_HEAD_MOTION
    motion_pose = STACKCHAN_MOTION_REST;
    motion_ready = motion_available = true;
    motion_changes = 0;
#endif
}
static interaction_t active_ai(void)
{
    interaction_t ctx = {.media=MEDIA_AI, .ai_requested=true, .expires=1790000600};
    strcpy(ctx.ai_request_id, AID); strcpy(ctx.ai_session_id, AID);
    strcpy(ctx.url, "retained-ai-url"); gate = connected = rtc_running = true; atomic_store(&phase, AI_ACTIVE);
#ifdef CONFIG_STACKCHAN_HEAD_MOTION
    motion_pose = STACKCHAN_MOTION_ATTENTIVE; motion_ready = true;
#endif
    return ctx;
}
static void snapshot(interaction_t *ctx, const char *json)
{ cJSON *j = cJSON_Parse(json); assert(j); assert(ingest_call(ctx,j)); cJSON_Delete(j); }

esp_http_client_handle_t esp_http_client_init(const esp_http_client_config_t *cfg)
{
    struct test_http *h = calloc(1,sizeof(*h)); assert(h); h->cfg = *cfg;
    assert(cfg->disable_auto_redirect && cfg->keep_alive_enable);
    assert(cfg->method == HTTP_METHOD_POST);
    assert((cfg->crt_bundle_attach == esp_crt_bundle_attach) ==
           (strncmp(STACKCHAN_CONTROL_URL,"https://",8) == 0));
    h->socket_fd=100+(int)http_created;
    ++http_created; esp_http_client_set_url(h,cfg->url); return h;
}
int esp_http_client_get_socket(esp_http_client_handle_t h)
{
    assert(h && h==control_client);++socket_queries;
    errno=EDOM; // Verify preservation starts before this public API call.
    return socket_missing ? -1 : h->socket_fd;
}
int setsockopt(int fd,int level,int option,const void *value,socklen_t size)
{
    assert(control_client && fd==control_client->socket_fd && fd>=0);
    assert(level==IPPROTO_TCP && option==TCP_NODELAY && size==sizeof(int) && *(const int *)value==1);
    ++socket_sets;socket_last_fd=fd;errno=socket_set_error ? socket_set_error : ERANGE;
    return socket_set_error ? -1 : 0;
}
int getsockopt(int fd,int level,int option,void *value,socklen_t *size)
{
    assert(control_client && fd==control_client->socket_fd && fd>=0);
    assert(level==IPPROTO_TCP && option==TCP_NODELAY && *size==sizeof(int));
    ++socket_reads;*(int *)value=socket_readback;
    if(socket_short_readback)*size=1;
    errno=socket_read_error ? socket_read_error : ERANGE;
    return socket_read_error ? -1 : 0;
}
int esp_crt_bundle_attach(void *unused) { (void)unused; return ESP_OK; }
int esp_http_client_set_url(esp_http_client_handle_t h,const char *url)
{ assert(strlen(url) < sizeof(h->url)); strcpy(h->url,url); h->cfg.url=h->url; return ESP_OK; }
int esp_http_client_set_timeout_ms(esp_http_client_handle_t h,int ms)
{ h->cfg.timeout_ms=ms; return ESP_OK; }
int esp_http_client_set_user_data(esp_http_client_handle_t h,void *data)
{ h->cfg.user_data=data; return ESP_OK; }
int esp_http_client_set_header(esp_http_client_handle_t h,const char *k,const char *v)
{ (void)h; (void)k; (void)v; return ESP_OK; }
int esp_http_client_set_post_field(esp_http_client_handle_t h,const char *body,int size)
{ assert(size < (int)sizeof(h->body)); if(size) memcpy(h->body,body,size); h->body[size]=0; return ESP_OK; }
static int emit_http_event(esp_http_client_handle_t h,int id,const char *data,int size)
{
#ifdef CONFIG_STACKCHAN_NETWORK_DIAGNOSTICS
    if(http_stage_events) now_us+=10000;
#endif
    esp_http_client_event_t event={.client=h,.user_data=h->cfg.user_data,.event_id=id,.data=data,.data_len=size,
                                 .header_key="Authorization",.header_value="never-log-header-secret"};
    int saved_errno=errno;
    esp_err_t result=h->cfg.event_handler(&event);
    if(id==HTTP_EVENT_ON_CONNECTED)assert(errno==saved_errno);
    return result;
}
#ifdef CONFIG_STACKCHAN_TLS_HANDSHAKE_DIAGNOSTICS
static bool tls_scope_active;
void stackchan_tls_diagnostics_begin(unsigned request)
{
    assert(request && !tls_scope_active);
    tls_scope_active = true;
}
void stackchan_tls_diagnostics_end(void)
{
    assert(tls_scope_active);
    tls_scope_active = false;
}
#endif
int esp_http_client_perform(esp_http_client_handle_t h)
{
#ifdef CONFIG_STACKCHAN_TLS_HANDSHAKE_DIAGNOSTICS
    assert(tls_scope_active);
#endif
    ++http_performed; http_last_timeout = h->cfg.timeout_ms;
    now_us += http_elapsed_us;
    if (http_emit_connected) {
        assert(emit_http_event(h,HTTP_EVENT_ON_CONNECTED,NULL,0) == ESP_OK);
    }
#ifdef CONFIG_STACKCHAN_NETWORK_DIAGNOSTICS
    if(http_stage_events) assert(emit_http_event(h,HTTP_EVENT_HEADERS_SENT,NULL,0)==ESP_OK);
#endif
    if (http_transport_error) return http_transport_error;
    if (reply_index >= reply_count) { fprintf(stderr,"Unexpected request %s %s\n",h->cfg.url,h->body); abort(); }
    reply_t r = replies[reply_index++];
    const char *path = h->cfg.url + strlen(STACKCHAN_CONTROL_URL);
    if (strcmp(path,r.path)) { fprintf(stderr,"Expected %s, got %s\n",r.path,path); abort(); }
    assert(!r.body_contains || strstr(h->body,r.body_contains));
    if (!strcmp(path,"/ai/heartbeat")) ++ai_heartbeats;
    if (!strcmp(path,"/ai/start")) record('A');
    if (!strcmp(path,"/ai/stop")) record('S');
    if (!strcmp(path,"/device/poll")) record('P');
    if (strstr(h->body,"\"action\":\"ready\"")) { assert(!gate); ++ready_requests; record('R'); }
    if (strstr(h->body,"\"action\":\"connected\"")) { assert(!gate); record('C'); }
    if (r.hook) r.hook();
    h->status = r.status;
#ifdef CONFIG_STACKCHAN_NETWORK_DIAGNOSTICS
    if(http_stage_events) {
        assert(emit_http_event(h,HTTP_EVENT_ON_STATUS_CODE,"never-log-status-payload",23)==ESP_OK);
        assert(emit_http_event(h,HTTP_EVENT_ON_HEADER,NULL,0)==ESP_OK);
        assert(emit_http_event(h,HTTP_EVENT_ON_HEADERS_COMPLETE,NULL,0)==ESP_OK);
    }
#endif
    int result=emit_http_event(h,HTTP_EVENT_ON_DATA,r.reply,http_reply_bytes>=0?http_reply_bytes:(int)strlen(r.reply));
    if(http_error_event) assert(emit_http_event(h,HTTP_EVENT_ERROR,NULL,0)==ESP_OK);
    if(!http_no_finish&&result==ESP_OK) assert(emit_http_event(h,HTTP_EVENT_ON_FINISH,NULL,0)==ESP_OK);
    if(http_disconnected) assert(emit_http_event(h,HTTP_EVENT_DISCONNECTED,NULL,0)==ESP_OK);
    return result;
}
int esp_http_client_get_status_code(esp_http_client_handle_t h) { return h->status; }
bool esp_http_client_is_complete_data_received(esp_http_client_handle_t h)
{ assert(h&&h==control_client);return !http_incomplete; }
bool esp_http_client_is_persistent_connection(esp_http_client_handle_t h)
{ assert(h&&h==control_client);return !http_nonpersistent; }
int esp_http_client_get_errno(esp_http_client_handle_t h)
{ assert(h && h == control_client); return http_errno; }
esp_err_t esp_http_client_get_and_clear_last_tls_error(esp_http_client_handle_t h,int *mbed,int *flags)
{
    assert(h && h == control_client); ++http_diagnostics;
    *mbed = http_mbed_error; *flags = http_cert_flags;
    int error = http_tls_error;
    http_tls_error = http_mbed_error = http_cert_flags = 0;
    return error;
}
int esp_http_client_cleanup(esp_http_client_handle_t h) { ++http_destroyed; free(h); return ESP_OK; }
void test_log(const char *format,...)
{
    va_list args; va_start(args,format);
    int size = vsnprintf(last_log,sizeof(last_log),format,args);
    va_end(args); assert(size >= 0 && size < (int)sizeof(last_log));
#ifdef CONFIG_STACKCHAN_NETWORK_DIAGNOSTICS
    if(!strncmp(last_log,"Control ",8)) {
        size_t used=strlen(trace_logs);assert(used+(size_t)size+2<sizeof(trace_logs));
        memcpy(trace_logs+used,last_log,size);trace_logs[used+size]='\n';trace_logs[used+size+1]=0;
    }
    if(!strncmp(last_log,"Control stages ",15)) ++trace_log_count;
#endif
    if(log_errno)errno=log_errno;
}
#ifdef CONFIG_STACKCHAN_NETWORK_DIAGNOSTICS
void esp_log_level_set(const char *tag,int level)
{ assert(!strcmp(tag,"esp-tls")&&level==ESP_LOG_DEBUG);++tls_log_enables; }
esp_err_t esp_wifi_sta_get_ap_info(wifi_ap_record_t *ap)
{ ++wifi_checks;if(wifi_unavailable)return ESP_FAIL;ap->rssi=-57;ap->primary=6;return ESP_OK; }
#endif
bool network_is_connected(void) { return online; }
bool media_sys_set_call_volume(bool human_call)
{
    assert(!gate && !rtc_running);
    volume_human = human_call;
    volume_selected = !volume_error;
    return volume_selected;
}
void stackchan_afe_set_human_call(bool enabled)
{
    assert(!gate && !rtc_running);
    assert(afe_mode_count < sizeof(afe_modes) / sizeof(afe_modes[0]));
    afe_modes[afe_mode_count++] = afe_human = enabled;
    afe_selected = true; record(enabled ? 'H' : 'I');
}
int start_webrtc(const char *url, const char *token)
{
    assert(!gate && !rtc_running && afe_selected); assert(url[0] && token[0]);
    assert(volume_selected && volume_human == afe_human);
    volume_selected = false;
    const char *prefix = afe_human ? "https://ap-webrtc-whip.ap.sd-rtn.com/pub/stackchan-human-" :
                                   "https://ap-webrtc-whip.ap.sd-rtn.com/pub/stackchan-ai-";
    assert(strncmp(url, prefix, strlen(prefix)) == 0);
    afe_selected = false; rtc_running = true; ++starts; connected=false; record('M'); return 0;
}
int stop_webrtc(void) { assert(!gate); ++stops; connected=rtc_running=false; record('X'); return 0; }
bool webrtc_is_connected(void) { return connected; }
bool webrtc_needs_restart(void) { return restart; }
void webrtc_set_uplink_enabled(bool enabled) { gate=enabled; record(enabled?'U':'D'); }
void query_webrtc(void) {}
void media_sys_query(void) {}
void stackchan_task_diagnostics(void) {}
uint32_t esp_random(void) { return 0x456789ab; }
int64_t esp_timer_get_time(void) { return now_us; }
static time_t test_time(time_t *out) { if(out) *out=wall_time; return wall_time; }
static int test_settimeofday(const struct timeval *value,void *unused) { (void)unused; wall_time=value->tv_sec; return 0; }
void *heap_caps_malloc(size_t n,unsigned flags) { (void)flags; return malloc(n); }
void heap_caps_free(void *p) { free(p); }
size_t heap_caps_get_free_size(unsigned flags) { (void)flags; return 65536; }
size_t heap_caps_get_minimum_free_size(unsigned flags) { (void)flags; return 65536; }
size_t heap_caps_get_largest_free_block(unsigned flags) { (void)flags; return 65536; }
TaskHandle_t xTaskCreateStaticPinnedToCore(void (*fn)(void *),const char *name,unsigned stack,void *arg,int prio,StackType_t *buf,StaticTask_t *tcb,int core)
{ (void)fn; (void)name; (void)stack; (void)arg; (void)prio; (void)tcb; (void)core; test_task_stack=buf;return (void *)1; }
void vTaskDelay(unsigned ticks) { now_us += ticks*1000; }

static void test_tap_generation(void)
{
    reset(); stackchan_interaction_tap(); assert(pending_command==COMMAND_START);
    unsigned epoch=atomic_load(&generation); assert(atomic_load(&phase)==AI_STARTING);
    stackchan_interaction_tap(); assert(!gate && pending_command==COMMAND_STOP);
    assert(!enable_uplink(epoch)); assert(atomic_load(&phase)==STOPPING);
    show_phase(AI_ACTIVE); assert(atomic_load(&phase)==STOPPING);
}
static void test_grant_validation(void)
{
    reset(); interaction_t ctx={0}; strcpy(ctx.call_id,CID);
    cJSON *j=cJSON_Parse(GRANT("ai",AID)); assert(read_grant(&ctx,j,MEDIA_AI));
    assert(!read_grant(&ctx,j,MEDIA_HUMAN)); cJSON_Delete(j);
    j=cJSON_Parse(GRANT("human",OTHER)); assert(!read_grant(&ctx,j,MEDIA_HUMAN)); cJSON_Delete(j);
    j=cJSON_Parse(GRANT("human",CID)); assert(read_grant(&ctx,j,MEDIA_HUMAN));
    cJSON_SetNumberValue(cJSON_GetObjectItem(j,"expires_at"),1790000901);
    assert(!read_grant(&ctx,j,MEDIA_HUMAN)); cJSON_Delete(j);
}
static void test_call_snapshots(void)
{
    reset(); interaction_t ctx=active_ai(); snapshot(&ctx,CALL_JSON("ringing","")); assert(ctx.resume_ai);
    snapshot(&ctx,CALL_JSON("accepting","")); int64_t accepted=ctx.accepting_since;
    now_us+=30000000; snapshot(&ctx,CALL_JSON("connecting","")); assert(ctx.accepting_since>accepted);
    int64_t connecting_at=ctx.accepting_since; now_us+=1000000;
    snapshot(&ctx,CALL_JSON("connecting","")); assert(ctx.accepting_since==connecting_at);
    cJSON *j=cJSON_Parse(CALL_JSON("ringing","")); assert(!ingest_call(&ctx,j)); cJSON_Delete(j);
    j=cJSON_Parse("{\"call\":{\"id\":\"" OTHER "\",\"state\":\"ringing\"}}"); assert(!ingest_call(&ctx,j)); cJSON_Delete(j);
    forget_call(&ctx); snapshot(&ctx,CALL_JSON("ended","caller_hangup")); assert(!ctx.call_id[0]);
    snapshot(&ctx,CALL_JSON("ringing","")); assert(!ctx.call_id[0]);
    atomic_store(&phase,RING_STARTING); assert(!strcmp(poll_state(&ctx),"transition"));
}
static void test_privacy_barrier_and_human_connect(void)
{
    reset(); interaction_t ctx=active_ai(); snapshot(&ctx,CALL_JSON("ringing","")); snapshot(&ctx,CALL_JSON("accepting",""));
    poll_reply(CALL_JSON("accepting","")); expect_reply("/ai/stop",NULL,"{}",503,NULL);
    accept_step(&ctx,0); assert_consumed(); assert(!gate && stops==1 && !ready_requests && starts==0);
    assert(ctx.ai_request_id[0]);
    now_us+=2000000;
    expect_reply("/device/poll","\"state\":\"transition\"",CALL_JSON("accepting",""),200,NULL);
    expect_reply("/ai/stop",NULL,STOPPED,200,NULL); poll_reply(CALL_JSON("accepting",""));
    expect_reply("/device/call","\"action\":\"ready\"",READY,200,NULL);
    accept_step(&ctx,0); assert_consumed(); assert(!gate && starts==1 && ready_requests==1);
    assert(ctx.media==MEDIA_HUMAN && !ctx.ai_request_id[0] && !ctx.ai_session_id[0]);
    assert(strchr(operations,'X') < strchr(operations,'R'));
    assert(strchr(operations,'S') < strchr(operations,'R'));
    connected=true; poll_reply(CALL_JSON("connecting",""));
    expect_reply("/device/call","\"action\":\"connected\"",CALL_JSON("active",""),200,NULL);
    human_step(&ctx,0); assert_consumed(); assert(gate && ctx.human_uplink && atomic_load(&phase)==HUMAN_ACTIVE);
    ctx.next_heartbeat=0; monitor_media(&ctx); assert(ai_heartbeats==0);
}
static void test_late_ready(void)
{
    reset(); interaction_t ctx={0}; strcpy(ctx.call_id,CID); ctx.call_state=CALL_ACCEPTING; ctx.accepting_since=now_us;
    poll_reply(CALL_JSON("accepting","")); poll_reply(CALL_JSON("accepting",""));
    expect_reply("/device/call","\"action\":\"ready\"",READY,200,stackchan_interaction_tap);
    accept_step(&ctx,0); assert_consumed(); assert(!gate && starts==0 && pending_command==COMMAND_END);
}
static void test_late_connected(void)
{
    reset(); interaction_t ctx={.media=MEDIA_HUMAN,.call_state=CALL_CONNECTING,.expires=1790000600}; strcpy(ctx.call_id,CID);
    connected=true; atomic_store(&phase,HUMAN_CONNECTING);
    poll_reply(CALL_JSON("connecting",""));
    expect_reply("/device/call","\"action\":\"connected\"",CALL_JSON("active",""),200,stackchan_interaction_tap);
    human_step(&ctx,0); assert_consumed(); assert(!gate && !ctx.human_uplink && pending_command==COMMAND_END);
}
static void test_remote_cancel_during_ready(void)
{
    reset(); interaction_t ctx={.call_state=CALL_ACCEPTING,.accepting_since=now_us}; strcpy(ctx.call_id,CID);
    poll_reply(CALL_JSON("accepting","")); poll_reply(CALL_JSON("accepting",""));
    expect_reply("/device/call","\"action\":\"ready\"",CALL_JSON("ended","caller_hangup"),200,NULL);
    accept_step(&ctx,0); assert_consumed(); assert(starts==0 && !gate && ctx.call_state==CALL_ENDED);
    finish_call(&ctx,0); assert(!ctx.ai_requested && !ctx.call_id[0] && atomic_load(&phase)==IDLE);
}
static void test_late_ai_grant(void)
{
    reset(); interaction_t ctx={.ai_requested=true}; poll_reply(NULL_CALL);
    expect_reply("/ai/start",NULL,GRANT("ai",AID),200,stackchan_interaction_tap);
    start_ai(&ctx,0); assert_consumed(); assert(!gate && starts==0 && ctx.ai_request_id[0]);
    assert(pending_command==COMMAND_STOP);
    pending_command=COMMAND_NONE; poll_reply(NULL_CALL); expect_reply("/ai/stop",NULL,STOPPED,200,NULL);
    handle_command(&ctx,COMMAND_STOP,atomic_load(&generation)); assert_consumed();
    assert(!ctx.ai_request_id[0] && atomic_load(&quiescent));
}
static void test_normal_resume_and_cleanup_ack(void)
{
    reset(); interaction_t ctx={.media=MEDIA_HUMAN,.resume_ai=true,.call_state=CALL_ENDED};
    strcpy(ctx.call_id,CID); strcpy(ctx.reason,"caller_hangup"); gate=true;
    finish_call(&ctx,0); assert(!gate && stops==1 && ctx.ai_requested && !ctx.call_id[0]);
    assert(atomic_load(&phase)==RESUMING);
    expect_reply("/device/poll","\"ai_session_id\":\"\",\"call_id\":\"\",\"media_connected\":false",CALL_JSON("ended","caller_hangup"),200,NULL);
    expect_reply("/ai/start",NULL,GRANT("ai",AID),200,NULL);
    poll_reply(CALL_JSON("ended","caller_hangup")); poll_reply(CALL_JSON("ended","caller_hangup"));
    start_ai(&ctx,0); assert_consumed(); assert(starts==1 && gate && ctx.media==MEDIA_AI);
    assert(strchr(operations,'X') < strchr(operations,'P'));
    assert(strchr(operations,'P') < strchr(operations,'A'));
}
static void test_ring_cancel_modes(void)
{
    reset(); interaction_t ctx=active_ai(); snapshot(&ctx,CALL_JSON("ringing","")); snapshot(&ctx,CALL_JSON("ended","caller_cancel"));
    gate=false; finish_call(&ctx,0); assert(gate && ctx.ai_requested && stops==0 && ctx.media==MEDIA_AI);
    reset(); ctx=active_ai(); ctx.ai_requested=false;
    snapshot(&ctx,CALL_JSON("ringing","")); snapshot(&ctx,CALL_JSON("ended","rejected"));
    expect_reply("/ai/stop",NULL,STOPPED,200,NULL); finish_call(&ctx,0); assert_consumed();
    assert(!gate && stops==1 && !ctx.ai_requested && ctx.media==MEDIA_NONE && atomic_load(&phase)==IDLE);
}
static void test_retry_ack_after_retained_cleanup(void)
{
    reset(); interaction_t ctx={.ai_requested=true}; strcpy(ctx.ai_request_id,AID); strcpy(ctx.ai_session_id,AID);
    poll_reply(NULL_CALL); expect_reply("/ai/stop",NULL,STOPPED,200,NULL);
    expect_reply("/device/poll","\"ai_session_id\":\"\",\"call_id\":\"\",\"media_connected\":false",NULL_CALL,200,NULL);
    expect_reply("/ai/start",NULL,GRANT("ai",AID),200,NULL);
    poll_reply(NULL_CALL); poll_reply(NULL_CALL); start_ai(&ctx,0);
    assert_consumed(); assert(starts==1 && gate);
    char *stopped=strchr(operations,'S'), *started=strchr(operations,'A');
    assert(stopped && started && strchr(stopped,'P') < started);
}
static void test_failure_never_resumes(void)
{
    reset(); interaction_t ctx={.media=MEDIA_HUMAN,.resume_ai=true,.ai_requested=true,.call_state=CALL_ENDED};
    strcpy(ctx.call_id,CID); strcpy(ctx.reason,"caller_timeout"); gate=true;
    expect_reply("/device/call","\"action\":\"end\"",CALL_JSON("ended","caller_timeout"),200,NULL);
    finish_call(&ctx,0); assert_consumed(); assert(!gate && stops==1 && !ctx.ai_requested && atomic_load(&phase)==FAILED);
    reset(); ctx=active_ai(); snapshot(&ctx,CALL_JSON("ringing",""));
    online=false; fail_closed(&ctx); assert(!gate && !ctx.ai_requested && stops==1 && !ctx.call_id[0]);
}
static void test_dsp_modes_follow_ai_human_ai(void)
{
    reset(); interaction_t ctx={.ai_requested=true};
    poll_reply(NULL_CALL); expect_reply("/ai/start",NULL,GRANT("ai",AID),200,NULL);
    poll_reply(NULL_CALL); poll_reply(NULL_CALL); start_ai(&ctx,0);
    assert_consumed(); assert(ctx.media==MEDIA_AI && starts==1 && afe_mode_count==1 && !afe_modes[0]);
    // A profile switch cannot occur while the previous capture still exists.
    assert(!open_media(&ctx,MEDIA_HUMAN,0)); assert(afe_mode_count==1 && rtc_running);

    snapshot(&ctx,CALL_JSON("ringing","")); snapshot(&ctx,CALL_JSON("accepting",""));
    poll_reply(CALL_JSON("accepting","")); expect_reply("/ai/stop",NULL,STOPPED,200,NULL);
    poll_reply(CALL_JSON("accepting","")); expect_reply("/device/call","\"action\":\"ready\"",READY,200,NULL);
    accept_step(&ctx,0); assert_consumed();
    assert(ctx.media==MEDIA_HUMAN && starts==2 && stops==1 && afe_mode_count==2 && afe_modes[1]);
    assert(strchr(operations,'X') < strchr(operations,'H'));

    snapshot(&ctx,CALL_JSON("ended","caller_hangup")); finish_call(&ctx,0);
    assert(ctx.media==MEDIA_NONE && ctx.ai_requested && stops==2 && !rtc_running);
    poll_reply(CALL_JSON("ended","caller_hangup")); expect_reply("/ai/start",NULL,GRANT("ai",AID),200,NULL);
    poll_reply(CALL_JSON("ended","caller_hangup")); poll_reply(CALL_JSON("ended","caller_hangup"));
    start_ai(&ctx,0); assert_consumed();
    assert(ctx.media==MEDIA_AI && starts==3 && afe_mode_count==3 && !afe_modes[2]);
}
static void test_volume_error_ends_accepted_call(void)
{
    reset();
    volume_error = true;
    interaction_t ctx = {0};
    snapshot(&ctx, CALL_JSON("ringing",""));
    snapshot(&ctx, CALL_JSON("accepting",""));
    poll_reply(CALL_JSON("accepting",""));
    poll_reply(CALL_JSON("accepting",""));
    expect_reply("/device/call","\"action\":\"ready\"",READY,200,NULL);
    expect_reply("/device/call","\"action\":\"end\"",CALL_JSON("ended","device_hangup"),200,NULL);
    accept_step(&ctx,0);
    assert_consumed();
    assert(volume_human && !volume_selected && starts == 0 && !gate);
    assert(atomic_load(&phase) == FAILED && ctx.media == MEDIA_NONE && !ctx.call_id[0]);
}
static void test_control_nodelay(void)
{
    reset();http_emit_connected=true;poll_reply(NULL_CALL);
    control_result_t r=control("/device/poll","{}",2000);assert(r.json);cJSON_Delete(r.json);
    assert(socket_queries==1 && socket_sets==1 && socket_last_fd==control_client->socket_fd);
    int first_fd=socket_last_fd;
#ifdef CONFIG_STACKCHAN_NETWORK_DIAGNOSTICS
    assert(socket_reads==1 && strstr(trace_logs,"set_result=0 read_result=0 read_errno=0 enabled=1"));
#else
    assert(socket_reads==0);
#endif
    http_emit_connected=false;poll_reply(NULL_CALL);
    r=control("/device/poll","{}",2000);assert(r.json);cJSON_Delete(r.json);
    assert(socket_queries==1 && socket_sets==1); // Warm reuse has no new event.
    assert(emit_http_event(control_client,HTTP_EVENT_HEADERS_SENT,NULL,0)==ESP_OK);
    assert(emit_http_event(control_client,HTTP_EVENT_ON_HEADER,NULL,0)==ESP_OK);
    assert(emit_http_event(control_client,HTTP_EVENT_ON_FINISH,NULL,0)==ESP_OK);
    assert(socket_queries==1 && socket_sets==1);
    http_transport_error=28679;
    r=control("/device/poll","{}",2000);assert(r.kind==CONTROL_TRANSPORT && !control_client);
    assert(socket_sets==1); // Failure does not replay or configure a dead socket.
    http_transport_error=0;http_emit_connected=true;poll_reply(NULL_CALL);
    r=control("/device/poll","{}",2000);assert(r.json);cJSON_Delete(r.json);
    assert(socket_queries==2 && socket_sets==2 && socket_last_fd!=first_fd);
    control_client->socket_fd=0; // fd 0 is valid; another real connect reconfigures it.
    errno=ENOTTY;log_errno=ENOSPC;
    assert(emit_http_event(control_client,HTTP_EVENT_ON_CONNECTED,NULL,0)==ESP_OK);
    assert(errno==ENOTTY && socket_queries==3 && socket_sets==3 && socket_last_fd==0);
    log_errno=0;assert_consumed();

    // Missing fd and failed set remain optional: the HTTP request still succeeds.
    for(unsigned missing=0;missing<2;++missing) {
        reset();socket_missing=missing;socket_set_error=EINVAL;log_errno=ENOSPC;
        http_emit_connected=true;poll_reply(NULL_CALL);errno=ENOTTY;
        r=control("/device/poll","{}",2000);assert(r.json);cJSON_Delete(r.json);
        assert(http_performed==1 && control_client && socket_queries==1);
        assert(socket_sets==(missing ? 0U : 1U) && socket_reads==0);
        assert_consumed();log_errno=0;
    }
#ifdef CONFIG_STACKCHAN_NETWORK_DIAGNOSTICS
    for(unsigned short_read=0;short_read<2;++short_read) {
        reset();http_emit_connected=true;socket_short_readback=short_read;
        socket_read_error=short_read ? 0 : EIO;log_errno=ENOSPC;
        poll_reply(NULL_CALL);errno=ENOTTY;
        r=control("/device/poll","{}",2000);assert(r.json);cJSON_Delete(r.json);
        assert(socket_sets==1 && socket_reads==1 && strstr(trace_logs,"enabled=-1"));
        assert_consumed();log_errno=0;
    }
#endif
}

static void test_control_reuse_and_failures(void)
{
    reset();
    poll_reply(NULL_CALL);
    control_result_t result = control("/device/poll", "{}", 2000);
    assert(result.kind==CONTROL_OK && result.json && control_client && http_created==1 && !http_destroyed);
    cJSON_Delete(result.json);
    esp_http_client_handle_t first = control_client;
    assert(!first->cfg.user_data && !first->body[0]);
    assert(first->cfg.timeout_ms == (strncmp(STACKCHAN_CONTROL_URL,"https://",8)==0 ? 5000 : 2000));
    expect_reply("/ai/start",NULL,"{}",200,NULL);
    result=control("/ai/start","{\"request_id\":\"test\"}",30000);
    assert(result.kind==CONTROL_OK && result.json && control_client==first && http_created==1 && first->cfg.timeout_ms==30000);
    assert(!first->cfg.user_data && !first->body[0]); cJSON_Delete(result.json);
    expect_reply("/device/call",NULL,"{}",409,NULL);
    result=control("/device/call","{}",2000);
    assert(!result.json && result.kind==CONTROL_HTTP && result.http_status==409);
    assert(!control_client && http_destroyed==1);
    poll_reply(NULL_CALL); result=control("/device/poll","{}",2000);
    assert(result.json && http_created==2); cJSON_Delete(result.json);
    http_transport_error=ESP_FAIL;
    result=control("/device/poll","{}",2000);
    assert(!result.json && result.kind==CONTROL_TRANSPORT && result.transport==ESP_FAIL);
    assert(!control_client && http_destroyed==2);
    assert_consumed(); // A failed transport never replays a state-changing POST.
    http_transport_error=0;
    expect_reply("/device/poll",NULL,"broken-json",200,NULL);
    result=control("/device/poll","{}",2000);
    assert(!result.json && result.kind==CONTROL_PROTOCOL && !control_client);
    expect_reply("/device/poll",NULL,"{} trailing data",200,NULL);
    result=control("/device/poll","{}",2000);
    assert(!result.json && result.kind==CONTROL_PROTOCOL && !control_client);
    char oversized[RESPONSE_BYTES+1]; memset(oversized,'x',sizeof(oversized)-1); oversized[sizeof(oversized)-1]=0;
    expect_reply("/device/poll",NULL,oversized,200,NULL);
    result=control("/device/poll","{}",2000);
    assert(!result.json && result.kind==CONTROL_PROTOCOL && !strcmp(result.code,"response_too_large"));
    assert(!control_client); assert_consumed();
}
static void test_control_error_classification(void)
{
    reset();
    expect_reply("/device/call",NULL,"{\"error\":\"cleanup_pending\"}",409,NULL);
    control_result_t r=control("/device/call","{}",2000);
    assert(!r.json && r.kind==CONTROL_PENDING && !strcmp(r.code,"cleanup_pending"));
    assert(control_client && !control_client->cfg.user_data && !control_client->body[0]);
    expect_reply("/device/call",NULL,"{\"error\":\"cleanup_pending\"}",403,NULL);
    r=control("/device/call","{}",2000);
    assert(!r.json && r.kind==CONTROL_AUTH && !control_client); // Status always wins over body.
    expect_reply("/device/call",NULL,"{\"error\":\"private-provider-text-and-token\"}",503,NULL);
    r=control("/device/call","{}",2000);
    assert(!r.json && r.kind==CONTROL_HTTP && !strcmp(r.code,"unclassified"));
    expect_reply("/device/poll",NULL,"[]",200,NULL);
    r=control("/device/poll","{}",2000);
    assert(!r.json && r.kind==CONTROL_PROTOCOL);
    const char *codes[] = {"session_not_active", "session_expired", "request_already_stopped", "human_call_in_progress"};
    for (unsigned i=0;i<sizeof(codes)/sizeof(codes[0]);++i) {
        char body[96]; snprintf(body,sizeof(body),"{\"error\":\"%s\"}",codes[i]);
        expect_reply("/ai/start",NULL,body,409,NULL);
        r=control("/ai/start","{}",2000);
        assert(!r.json && r.kind==CONTROL_HTTP && !strcmp(r.code,codes[i]));
    }
    assert_consumed();
}
static void cancel_during_cold_poll(void)
{
    stackchan_interaction_tap(); // Start intent arrives while the standby request waits.
    stackchan_interaction_tap(); // Immediate cancellation still wins over its reply.
}

static void test_cold_standby_poll_timeout(void)
{
    bool secure = strncmp(STACKCHAN_CONTROL_URL,"https://",8) == 0;
    int regular = secure ? 5000 : 2000;
    reset(); interaction_t ctx={0};
    poll_reply(NULL_CALL); assert(poll_device(&ctx));
    assert(http_last_timeout == (secure ? 15000 : 2000));
    assert(http_created == 1 && http_performed == 1 && !http_diagnostics);
    poll_reply(NULL_CALL); assert(poll_device(&ctx));
    assert(http_last_timeout == regular && http_created == 1); assert_consumed();

    reset(); ctx = (interaction_t){0}; atomic_store(&phase,FAILED);
    poll_reply(NULL_CALL); assert(poll_device(&ctx));
    assert(http_last_timeout == (secure ? 15000 : 2000)); assert_consumed();

    // Every active/transition phase keeps the old bound, including cold clients.
    const phase_t phases[] = {AI_STARTING,AI_ACTIVE,RING_STARTING,RINGING,ACCEPTING,
                             HUMAN_CONNECTING,HUMAN_ACTIVE,RESUMING,STOPPING};
    for (unsigned i=0; i<sizeof(phases)/sizeof(phases[0]); ++i) {
        reset(); ctx = (interaction_t){0}; atomic_store(&phase,phases[i]);
        poll_reply(NULL_CALL); assert(poll_device(&ctx));
        assert(http_last_timeout == regular); assert_consumed();
    }
    // Do not extend retained cloud cleanup or an intent not yet consumed by the worker.
    for (unsigned i=0; i<6; ++i) {
        reset(); ctx = (interaction_t){0};
        if (i == 0) strcpy(ctx.ai_request_id,AID);
        if (i == 1) strcpy(ctx.ai_session_id,AID);
        if (i == 2) ctx.ai_requested = true;
        if (i == 3) ctx.media = MEDIA_AI;
        if (i == 4) pending_command = COMMAND_START;
        if (i == 5) atomic_store(&shutting_down,true);
        poll_reply(NULL_CALL); assert(poll_device(&ctx));
        assert(http_last_timeout == regular); assert_consumed();
    }
    reset(); ctx = active_ai();
    poll_reply(NULL_CALL); assert(poll_device(&ctx));
    assert(http_last_timeout == regular && gate && ctx.media == MEDIA_AI); assert_consumed();

    reset(); ctx = (interaction_t){0};
    expect_reply("/device/poll",NULL,NULL_CALL,200,cancel_during_cold_poll);
    assert(poll_device(&ctx)); assert_consumed();
    assert(http_last_timeout == (secure ? 15000 : 2000));
    assert(!current(0) && pending_command == COMMAND_STOP && atomic_load(&phase) == STOPPING);
    assert(!gate && !starts && http_performed == 1);
}

static void test_transport_diagnostics_before_cleanup(void)
{
    reset();
    http_transport_error=28674; http_errno=110; http_tls_error=0x8006;
    http_mbed_error=-0x6800; http_cert_flags=8; http_elapsed_us=5123000;
    control_result_t r=control("/device/poll","{\"private\":\"never-log-this\"}",2000);
    assert(r.kind == CONTROL_TRANSPORT && !control_client && http_destroyed == 1);
    assert(http_performed == 1 && http_diagnostics == 1); // No automatic POST replay.
    assert(strstr(last_log,"elapsed_ms=5123 errno=110 tls=32774 mbed=-26624 certflags=8 connected=0"));
    assert(strstr(last_log,strncmp(STACKCHAN_CONTROL_URL,"https://",8)==0 ? "timeout_ms=5000" : "timeout_ms=2000"));
    assert(!strstr(last_log,STACKCHAN_CONTROL_URL) && !strstr(last_log,STACKCHAN_CONTROL_KEY));
    assert(!strstr(last_log,"never-log-this"));
    assert(!http_tls_error && !http_mbed_error && !http_cert_flags);

    // Connected is per request: a warm socket must not inherit an earlier event.
    reset(); http_emit_connected=true; poll_reply(NULL_CALL);
    r=control("/device/poll","{}",2000); assert(r.json); cJSON_Delete(r.json);
    assert(!http_diagnostics);
    http_transport_error=28674; http_emit_connected=false;
    r=control("/device/poll","{}",2000);
    assert(r.kind == CONTROL_TRANSPORT && strstr(last_log,"connected=0"));
    assert(http_created == 1 && http_destroyed == 1 && http_performed == 2);

    reset(); http_emit_connected=true; http_transport_error=ESP_FAIL;
    r=control("/device/poll","{}",2000);
    assert(r.kind == CONTROL_TRANSPORT && strstr(last_log,"connected=1"));
    assert(http_diagnostics == 1 && http_destroyed == 1);
}

#ifdef CONFIG_STACKCHAN_NETWORK_DIAGNOSTICS
static void test_network_stage_trace(void)
{
    reset();assert(stackchan_interaction_init()==0&&tls_log_enables==1);
    assert(stackchan_interaction_init()==0&&tls_log_enables==1);
    free(test_task_stack);test_task_stack=NULL;worker=NULL;
    http_stage_events=http_emit_connected=true;
    poll_reply(NULL_CALL);control_result_t r=control("/device/poll","{}",2000);
    assert(r.json);cJSON_Delete(r.json);
    assert(trace_log_count==1&&!wifi_checks);
    assert(strstr(trace_logs,"req=1 handle=1 connection=1 cold_handle=1 kind=0 status=200 elapsed_ms=70 recovery=0"));
    assert(strstr(trace_logs,"connected=1/10 headers_sent=1/20 status=1/30 headers_complete=1/50 body=1/60 body_bytes=13 finish=1/70"));
    http_emit_connected=false;poll_reply(NULL_CALL);
    r=control("/device/poll","{}",2000);assert(r.json);cJSON_Delete(r.json);
    assert(trace_log_count==1&&trace_request==2&&trace_handle==1&&trace_connection==1);

    http_transport_error=28679;
    r=control("/device/poll","{\"private\":\"never-log-body-secret\"}",2000);
    assert(r.kind==CONTROL_TRANSPORT&&!control_client&&trace_log_count==2&&wifi_checks==1);
    assert(strstr(trace_logs,"req=3 handle=1 connection=1 cold_handle=0"));
    assert(strstr(trace_logs,"connected=0/-1 headers_sent=1/10 status=0/-1 headers_complete=0/-1 body=0/-1 body_bytes=0 finish=0/-1"));
    assert(strstr(trace_logs,"wifi_result=0 rssi=-57 channel=6 internal_free=65536 internal_largest=65536"));
    assert(!trace_current_connection);
    http_transport_error=0;http_emit_connected=true;poll_reply(NULL_CALL);
    r=control("/device/poll","{}",2000);assert(r.json);cJSON_Delete(r.json);
    assert(trace_log_count==3&&strstr(trace_logs,"req=4 handle=2 connection=2 cold_handle=1 kind=0 status=200 elapsed_ms=70 recovery=1"));
    http_emit_connected=false;poll_reply(NULL_CALL);
    r=control("/device/poll","{}",2000);assert(r.json);cJSON_Delete(r.json);
    assert(trace_log_count==3&&!trace_recovering&&http_performed==5);
    assert(!strstr(trace_logs,STACKCHAN_CONTROL_KEY)&&!strstr(trace_logs,STACKCHAN_CONTROL_URL));
    assert(!strstr(trace_logs,"never-log-body-secret")&&!strstr(trace_logs,"never-log-header-secret")&&!strstr(trace_logs,"never-log-status-payload"));

    reset();http_transport_error=28674;wifi_unavailable=true;
    r=control("/device/poll","{}",2000);
    assert(r.kind==CONTROL_TRANSPORT&&strstr(trace_logs,"connection=0 cold_handle=1"));
    assert(strstr(trace_logs,"wifi_result=-1 rssi=-128 channel=0"));

    // Counts are bounded even if an overflowing response keeps emitting events.
    response_t response={0};response.trace.body_bytes=UINT_MAX-1;
    response.trace.count[TRACE_BODY]=UINT_MAX;
    esp_http_client_event_t event={.user_data=&response,.event_id=HTTP_EVENT_ON_DATA,.data="{}",.data_len=2};
    assert(receive_http(&event)==ESP_OK&&response.trace.body_bytes==UINT_MAX&&response.trace.count[TRACE_BODY]==UINT_MAX);
    response.used=RESPONSE_BYTES-2;
    assert(receive_http(&event)==ESP_FAIL&&response.overflow);
    assert(response.trace.body_bytes==UINT_MAX);
    event.user_data=NULL;assert(receive_http(&event)==ESP_OK); // Cleared borrowed callback pointer.
}
#endif

static void test_idle_backoff_and_active_failure(void)
{
    reset(); interaction_t ctx={0};
    for (unsigned i=0;i<10;++i) {
        expect_reply("/device/poll",NULL,"{}",503,NULL);
        assert(!poll_or_close(&ctx));
        int64_t ceiling=POLL_US << (i<5?i+1:5);
        if (ceiling>IDLE_POLL_MAX_US) ceiling=IDLE_POLL_MAX_US;
        assert(ctx.next_poll-now_us>=ceiling/2 && ctx.next_poll-now_us<=ceiling);
        assert(ctx.idle_poll_failures<=5 && !gate && starts==0);
        now_us=ctx.next_poll;
    }
    poll_reply(NULL_CALL); assert(poll_device(&ctx));
    assert(ctx.idle_poll_failures==0 && ctx.next_poll==now_us+POLL_US);
    expect_reply("/device/poll",NULL,"{}",503,NULL); assert(!poll_device(&ctx));
    handle_command(&ctx,COMMAND_START,0);
    assert(ctx.next_poll==0 && ctx.idle_poll_failures==0 && ctx.ai_requested);
    assert_consumed();

    reset(); ctx=active_ai(); ctx.idle_poll_failures=5;
    expect_reply("/device/poll",NULL,"{}",503,NULL);
    expect_reply("/ai/stop",NULL,STOPPED,200,NULL);
    assert(!poll_or_close(&ctx)); assert_consumed();
    assert(!gate && !rtc_running && !ctx.ai_requested && ctx.media==MEDIA_NONE);
    assert(stops==1 && ctx.idle_poll_failures==0 && ctx.next_poll==now_us+POLL_US);
    assert(atomic_load(&phase)==FAILED);
}
static void test_standby_service_error_reuse(void)
{
#ifndef TEST_HTTP_EXPERIMENT
    reset();
    interaction_t idle = {0};
    expect_reply("/device/poll", NULL, SERVICE_UNAVAILABLE, 503, NULL);
    assert(!poll_or_close(&idle));
    assert(!control_client && http_destroyed == 1 && http_performed == 1);
    assert(idle.idle_poll_failures == 1 && !gate && !starts);
    assert_consumed();
    return;
#endif
    const int allowed[] = {502,503,504};
    for(unsigned i=0;i<sizeof(allowed)/sizeof(allowed[0]);++i){
        reset();interaction_t ctx={0};http_emit_connected=true;
        expect_reply("/device/poll",NULL,SERVICE_UNAVAILABLE,allowed[i],NULL);
        assert(!poll_or_close(&ctx));
        assert(control_client&&http_created==1&&!http_destroyed&&http_performed==1);
        assert(ctx.idle_poll_failures==1&&ctx.next_poll-now_us>=POLL_US&&ctx.next_poll-now_us<=2*POLL_US);
        assert(!gate&&!starts&&atomic_load(&phase)==FAILED);
        esp_http_client_handle_t retained=control_client;
        assert(!retained->cfg.user_data&&!retained->body[0]);
        now_us=ctx.next_poll;http_emit_connected=false;poll_reply(NULL_CALL);
        assert(poll_device(&ctx)&&control_client==retained&&http_created==1&&!http_destroyed);
        assert(http_performed==2&&socket_sets==1&&ctx.idle_poll_failures==0&&ctx.next_poll==now_us+POLL_US);
        assert_consumed(); // One request per scheduled poll; never replay a POST.
    }

    const int rejected_status[] = {500,501,505,599,401,403};
    for(unsigned i=0;i<sizeof(rejected_status)/sizeof(rejected_status[0]);++i){
        reset();interaction_t ctx={0};
        expect_reply("/device/poll",NULL,SERVICE_UNAVAILABLE,rejected_status[i],NULL);
        assert(!poll_device(&ctx)&&!control_client&&http_destroyed==1&&http_performed==1);assert_consumed();
    }
    const char *rejected_body[] = {
        "{}", "not-json", "{\"error\":\"unknown-provider-text\"}",
        "{\"error\":\"service_not_enabled\"}", SERVICE_UNAVAILABLE " trailing",
        "{\"error\":\"service_unavailable\",\"extra\":true}",
        "{\"error\":\"service_unavailable\",\"error\":\"forbidden\"}",
        "[{\"error\":\"service_unavailable\"}]",
        "{\"error\":\"service_unavailable\\u0000hidden\"}",
    };
    for(unsigned i=0;i<sizeof(rejected_body)/sizeof(rejected_body[0]);++i){
        reset();interaction_t ctx={0};
        expect_reply("/device/poll",NULL,rejected_body[i],502,NULL);
        assert(!poll_device(&ctx)&&!control_client&&http_destroyed==1&&http_performed==1);assert_consumed();
    }
    reset();interaction_t ctx={0};
    const char embedded[] = SERVICE_UNAVAILABLE "\0hidden";http_reply_bytes=sizeof(embedded)-1;
    expect_reply("/device/poll",NULL,embedded,502,NULL);
    assert(!poll_device(&ctx)&&!control_client&&http_destroyed==1);assert_consumed();

    for(int mode=0;mode<5;++mode){
        reset();ctx=(interaction_t){0};
        http_no_finish=mode==0;http_incomplete=mode==1;http_nonpersistent=mode==2;
        http_error_event=mode==3;http_disconnected=mode==4;
        expect_reply("/device/poll",NULL,SERVICE_UNAVAILABLE,502,NULL);
        assert(!poll_device(&ctx)&&!control_client&&http_destroyed==1&&http_performed==1);assert_consumed();
    }
    reset();ctx=(interaction_t){0};http_transport_error=28679;
    assert(!poll_device(&ctx)&&!control_client&&http_destroyed==1&&http_performed==1);assert_consumed();
    reset();ctx=(interaction_t){0};expect_reply("/device/poll",NULL,SERVICE_UNAVAILABLE,502,NULL);
    assert(!poll_device(&ctx)&&control_client);
    now_us=ctx.next_poll;http_transport_error=28679;
    assert(!poll_device(&ctx)&&!control_client&&http_created==1&&http_destroyed==1&&http_performed==2);assert_consumed();

    // Maximum accepted payload is 2047 bytes plus its NUL. Overflow always closes.
    char boundary[RESPONSE_BYTES+1];size_t prefix=strlen(SERVICE_UNAVAILABLE);
    memcpy(boundary,SERVICE_UNAVAILABLE,prefix);memset(boundary+prefix,' ',sizeof(boundary)-prefix);
    boundary[RESPONSE_BYTES-1]=0;
    reset();ctx=(interaction_t){0};expect_reply("/device/poll",NULL,boundary,503,NULL);
    assert(!poll_device(&ctx)&&control_client&&!http_destroyed);assert_consumed();
    boundary[RESPONSE_BYTES-1]=' ';boundary[RESPONSE_BYTES]=0;
    reset();ctx=(interaction_t){0};expect_reply("/device/poll",NULL,boundary,503,NULL);
    assert(!poll_device(&ctx)&&!control_client&&http_destroyed==1);assert_consumed();

    const phase_t phases[] = {AI_STARTING,AI_ACTIVE,RING_STARTING,RINGING,ACCEPTING,
                             HUMAN_CONNECTING,HUMAN_ACTIVE,RESUMING,STOPPING};
    for(unsigned i=0;i<sizeof(phases)/sizeof(phases[0]);++i){
        reset();ctx=(interaction_t){0};atomic_store(&phase,phases[i]);
        expect_reply("/device/poll",NULL,SERVICE_UNAVAILABLE,502,NULL);
        assert(!poll_device(&ctx)&&!control_client&&http_destroyed==1);assert_consumed();
    }
    for(int mode=0;mode<7;++mode){
        reset();ctx=(interaction_t){0};
        if(mode==0)strcpy(ctx.ai_request_id,AID);
        if(mode==1)strcpy(ctx.ai_session_id,AID);
        if(mode==2)strcpy(ctx.call_id,CID);
        if(mode==3)ctx.media=MEDIA_AI;
        if(mode==4)ctx.ai_requested=true;
        if(mode==5)pending_command=COMMAND_START;
        if(mode==6)atomic_store(&shutting_down,true);
        expect_reply("/device/poll",NULL,SERVICE_UNAVAILABLE,502,NULL);
        assert(!poll_device(&ctx)&&!control_client&&http_destroyed==1);assert_consumed();
    }
    reset();ctx=(interaction_t){0};
    expect_reply("/device/poll",NULL,SERVICE_UNAVAILABLE,502,cancel_during_cold_poll);
    assert(!poll_device(&ctx)&&!control_client&&http_performed==1&&pending_command==COMMAND_STOP);
    assert(!current(0)&&!gate&&!starts);assert_consumed();

    // Every direct/active/cleanup request keeps the previous close policy.
    const char *paths[]={"/device/poll","/device/call","/ai/start","/ai/stop","/ai/heartbeat"};
    for(unsigned i=0;i<sizeof(paths)/sizeof(paths[0]);++i){
        reset();expect_reply(paths[i],NULL,SERVICE_UNAVAILABLE,502,NULL);
        control_result_t r=control(paths[i],"{}",2000);
        assert(r.kind==CONTROL_HTTP&&!r.json&&!control_client&&http_destroyed==1&&http_performed==1);assert_consumed();
    }
    reset();ctx=active_ai();
    expect_reply("/device/poll",NULL,SERVICE_UNAVAILABLE,502,NULL);
    expect_reply("/ai/stop",NULL,STOPPED,200,NULL);
    assert(!poll_or_close(&ctx)&&!gate&&!rtc_running&&ctx.media==MEDIA_NONE&&stops==1);
    assert(http_created==2&&http_destroyed==1&&http_performed==2&&atomic_load(&phase)==FAILED);assert_consumed();

    reset();ctx=(interaction_t){.media=MEDIA_HUMAN,.call_state=CALL_ACTIVE,.human_uplink=true};
    strcpy(ctx.call_id,CID);gate=rtc_running=true;atomic_store(&phase,HUMAN_ACTIVE);
    expect_reply("/device/poll",NULL,SERVICE_UNAVAILABLE,504,NULL);
    expect_reply("/device/call","\"action\":\"end\"",CALL_JSON("ended","device_hangup"),200,NULL);
    assert(!poll_or_close(&ctx)&&!gate&&!rtc_running&&ctx.media==MEDIA_NONE&&stops==1);
    assert(http_created==2&&http_destroyed==1&&http_performed==2&&atomic_load(&phase)==FAILED);assert_consumed();

    reset();ctx=active_ai();ctx.next_heartbeat=now_us;
    expect_reply("/ai/heartbeat",NULL,SERVICE_UNAVAILABLE,503,NULL);
    expect_reply("/ai/stop",NULL,STOPPED,200,NULL);
    monitor_media(&ctx);
    assert(!gate&&!rtc_running&&ctx.media==MEDIA_NONE&&stops==1&&http_created==2&&http_destroyed==1);
    assert(http_performed==2&&ai_heartbeats==1&&atomic_load(&phase)==FAILED);assert_consumed();
}
static void test_ready_pending_and_auth_failure(void)
{
    reset(); interaction_t ctx={.call_state=CALL_ACCEPTING,.accepting_since=now_us}; strcpy(ctx.call_id,CID);
    poll_reply(CALL_JSON("accepting","")); poll_reply(CALL_JSON("accepting",""));
    expect_reply("/device/call",NULL,"{\"error\":\"cleanup_pending\"}",409,NULL);
    accept_step(&ctx,0); assert(!gate && !starts && ctx.call_state==CALL_ACCEPTING);
    assert(control_client); assert_consumed();
    now_us+=POLL_US;
    poll_reply(CALL_JSON("accepting","")); poll_reply(CALL_JSON("accepting",""));
    expect_reply("/device/call",NULL,"{\"error\":\"forbidden\"}",403,NULL);
    expect_reply("/device/call","\"action\":\"end\"",CALL_JSON("ended","device_hangup"),200,NULL);
    accept_step(&ctx,0); assert(!gate && !starts && !ctx.call_id[0]);
    assert(atomic_load(&phase)==FAILED); assert_consumed();
}

#ifdef CONFIG_STACKCHAN_HEAD_MOTION
static void test_motion_incoming_and_announcement_gate(void)
{
    reset(); interaction_t ctx={0};
    show_phase(IDLE);
    assert(motion_pose==STACKCHAN_MOTION_REST);
    snapshot(&ctx,CALL_JSON("ringing",""));
    show_phase(RINGING);
    assert(motion_pose==STACKCHAN_MOTION_ATTENTIVE && !motion_ready && motion_changes==1);
    start_ai_when_pose_ready(&ctx,0);
    assert(starts==0 && !ctx.ai_request_id[0]); assert_consumed();
    // UI remains tappable, but the cloud cannot schedule its existing spoken
    // question until the device reports ringing after the initial lift.
    assert(!strcmp(stackchan_interaction_label(),"CALL TAP TO ANSWER"));
    expect_reply("/device/poll","\"state\":\"transition\"",CALL_JSON("ringing",""),200,NULL);
    assert(poll_device(&ctx));
    show_phase(RINGING); show_phase(RING_STARTING); show_phase(RINGING);
    assert(motion_changes==1); // Repeated snapshots never restart the lift.
    motion_ready=true;
    expect_reply("/device/poll","\"state\":\"ringing\"",CALL_JSON("ringing",""),200,NULL);
    assert(poll_device(&ctx)); assert_consumed();
    strcpy(ctx.reason,"caller_cancel");
    finish_call(&ctx,0);
    assert(motion_pose==STACKCHAN_MOTION_REST && !ctx.call_id[0]);

    reset(); ctx=active_ai();
    snapshot(&ctx,CALL_JSON("ringing","")); show_phase(RINGING);
    assert(motion_pose==STACKCHAN_MOTION_ATTENTIVE && motion_ready && motion_changes==0);
    assert(!strcmp(poll_state(&ctx),"ringing")); // Already lifted for AI.
    motion_available=false; motion_ready=false;
    assert(!strcmp(poll_state(&ctx),"ringing")); // Motor fault cannot block calling.
}

static void test_motion_settled_or_disabled_starts_ai(void)
{
    for (unsigned disabled=0; disabled<2; ++disabled) {
        reset(); interaction_t ctx={0};
        handle_command(&ctx,COMMAND_START,0);
        start_ai_when_pose_ready(&ctx,0);
        assert(starts==0 && !ctx.ai_request_id[0]); assert_consumed();
        if (disabled) motion_available=false;
        else motion_ready=true;
        poll_reply(NULL_CALL);
        expect_reply("/ai/start",NULL,GRANT("ai",AID),200,NULL);
        poll_reply(NULL_CALL); poll_reply(NULL_CALL);
        start_ai_when_pose_ready(&ctx,0);
        assert_consumed(); assert(starts==1 && gate && ctx.media==MEDIA_AI);
        assert(motion_changes==1); // Starting AI does not retrigger its lift.
    }
}

static void test_motion_accept_cancel_and_fault(void)
{
    reset(); interaction_t ctx={0};
    handle_command(&ctx,COMMAND_START,0);
    assert(motion_pose==STACKCHAN_MOTION_ATTENTIVE && !motion_ready);
    start_ai_when_pose_ready(&ctx,0);
    assert(starts==0 && !ctx.ai_request_id[0]); assert_consumed();
    stackchan_interaction_tap();
    assert(pending_command==COMMAND_STOP && motion_pose==STACKCHAN_MOTION_HOLD);

    reset(); ctx=(interaction_t){0};
    snapshot(&ctx,CALL_JSON("ringing","")); show_phase(RINGING);
    stackchan_interaction_tap();
    assert(pending_command==COMMAND_ACCEPT && !gate);
    assert(motion_pose==STACKCHAN_MOTION_HOLD);
    show_phase(RINGING); // Late worker phase cannot undo the queued acceptance.
    assert(motion_pose==STACKCHAN_MOTION_HOLD);
    pending_command=COMMAND_NONE;
    show_phase(ACCEPTING); show_phase(HUMAN_CONNECTING); show_phase(HUMAN_ACTIVE);
    assert(motion_pose==STACKCHAN_MOTION_HOLD);
    stackchan_interaction_tap();
    assert(pending_command==COMMAND_END && motion_pose==STACKCHAN_MOTION_HOLD);
    show_phase(AI_ACTIVE); assert(motion_pose==STACKCHAN_MOTION_HOLD);
    stackchan_interaction_shutdown();
    assert(motion_pose==STACKCHAN_MOTION_OFF);
    show_phase(IDLE); assert(motion_pose==STACKCHAN_MOTION_OFF);

    reset(); ctx=active_ai(); online=false;
    fail_closed(&ctx);
    assert(motion_pose==STACKCHAN_MOTION_HOLD && !gate && ctx.media==MEDIA_NONE);
    assert(atomic_load(&phase)==FAILED && !ctx.ai_requested);
    assert_consumed();
}
#endif

int main(void)
{
    test_tap_generation(); test_grant_validation(); test_call_snapshots();
    test_privacy_barrier_and_human_connect(); test_late_ready(); test_late_connected();
    test_remote_cancel_during_ready();
    test_late_ai_grant(); test_normal_resume_and_cleanup_ack(); test_ring_cancel_modes();
    test_retry_ack_after_retained_cleanup();
    test_failure_never_resumes();
    test_dsp_modes_follow_ai_human_ai();
    test_volume_error_ends_accepted_call();
    test_control_nodelay(); test_control_reuse_and_failures(); test_control_error_classification();
    puts("PASS: control-only TCP_NODELAY per connection, warm reuse, reconnect, fd 0, optional failure/readback and full errno preservation");
    test_cold_standby_poll_timeout(); test_transport_diagnostics_before_cleanup();
#ifdef CONFIG_STACKCHAN_NETWORK_DIAGNOSTICS
    test_network_stage_trace();
#endif
    test_idle_backoff_and_active_failure(); test_standby_service_error_reuse(); test_ready_pending_and_auth_failure();
    puts("PASS: only complete known standby502/503/504 retain persistent client; bounded body/FINISH/errors/cancellation close; no POST replay and active poll/heartbeat fail closed");
#ifdef CONFIG_STACKCHAN_HEAD_MOTION
    test_motion_incoming_and_announcement_gate(); test_motion_accept_cancel_and_fault();
    test_motion_settled_or_disabled_starts_ai();
    puts("PASS: optional motion idle/lift announcement gate, already-attentive AI, motor failure fallback, human hold, cancellation and shutdown");
#endif
    close_control();
#ifdef CONFIG_STACKCHAN_TLS_HANDSHAKE_DIAGNOSTICS
    assert(!tls_scope_active);
    puts("PASS: TLS diagnostic scope surrounds perform, including transport errors and cancelled late replies");
#endif
    puts("PASS: touch cancellation, scoped grants, monotonic call phases, cleanup privacy barrier, human-only heartbeat policy, late grants/connection replies, cleanup ack before AI resume, temporary ringing cleanup, fail-closed network/lease ends, DSP AI/human/AI mode after prior capture closes");
    printf("PASS: %s persistent control, TLS CA/no redirects, bounded cloud timeout, response pointer cleanup, classified HTTP/auth/pending/transport/protocol errors, bounded idle backoff and immediate active failure closure\n", STACKCHAN_CONTROL_URL);
}
