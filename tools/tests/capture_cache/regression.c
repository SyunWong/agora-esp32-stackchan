#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define ESP_OK 0
#define ESP_CAPTURE_ERR_OK 0
#define ESP_CAPTURE_ERR_NOT_SUPPORTED -1
#define ESP_CAPTURE_ERR_INTERNAL -2
#define VAD_CHECKING_STARTED 1
#define TAG "test"
#define ESP_LOGI(tag,...) do { if(0) { (void)(tag); printf(__VA_ARGS__); } } while(0)
#define ESP_LOGE ESP_LOGI
typedef int esp_capture_err_t;
typedef void esp_capture_audio_src_if_t;
typedef struct { int vad_state; void *vad_q; } audio_aec_vad_res_t;
typedef struct { int size; uint8_t *data; uint32_t pts; } esp_capture_stream_frame_t;
typedef struct { int ret_value, data_size; int16_t *data; } afe_fetch_result_t;
typedef struct {
 int (*get_feed_chunksize)(void *);
 int (*get_fetch_chunksize)(void *);
 afe_fetch_result_t *(*fetch)(void *);
} fake_afe_t;
typedef struct {
 bool start,in_quit,in_error,wait_feeding;
 uint64_t samples;
 struct { int sample_rate; } info;
 int cache_size,fetch_cache_size,cached_read_pos,cache_fill;
 uint8_t *cached_frame;
 audio_aec_vad_res_t *vad_res;
 fake_afe_t *afe_handle;
 void *afe_data;
} audio_aec_src_t;
static int feed_samples,fetch_samples,fetch_count,next_sample;
static size_t allocated;
static int16_t fetched_pcm[1024];
static afe_fetch_result_t result;
static void *capture_calloc(int n,int size)
{ assert(n==1 && size>0); allocated=size; uint8_t *p=calloc(1,size+32); assert(p); memset(p+size,0xa5,32); return p; }
static int msg_q_recv(void *q,int *v,int size,bool wait) { (void)q;(void)v;(void)size;(void)wait; return 0; }
static void dump_data(int type,void *data,int size) { (void)type;(void)data;(void)size; }
static int get_feed(void *ctx) { (void)ctx; return feed_samples; }
static int get_fetch(void *ctx) { (void)ctx; return fetch_samples; }
static afe_fetch_result_t *fetch(void *ctx)
{
    (void)ctx; assert(++fetch_count<100); // A dropped-frame loop fails promptly.
    for(int i=0;i<fetch_samples;++i) fetched_pcm[i]=(int16_t)next_sample++;
    result=(afe_fetch_result_t){.ret_value=ESP_OK,.data_size=fetch_samples*2,.data=fetched_pcm};
    return &result;
}
#include "read_frame.inc"
static void configure(audio_aec_src_t *src)
{
#include "sizing.inc"
}
static void run_case(int feed,int fetch_size,int frame_samples)
{
    feed_samples=feed; fetch_samples=fetch_size; fetch_count=next_sample=0;
    fake_afe_t iface={get_feed,get_fetch,fetch};
    audio_aec_src_t src={.start=true,.info={16000},.afe_handle=&iface};
    configure(&src);
    assert(src.cache_size==feed*2);
    assert(allocated==(size_t)(feed>fetch_size?feed:fetch_size)*2);
    int16_t output[320];
    for(int frame=0;frame<8;++frame) {
        esp_capture_stream_frame_t request={.size=frame_samples*2,.data=(uint8_t *)output};
        assert(audio_aec_src_read_frame(&src,&request)==ESP_CAPTURE_ERR_OK);
        assert(request.pts==(uint32_t)frame*frame_samples/16);
        for(int i=0;i<frame_samples;++i) assert(output[i]==frame*frame_samples+i);
        for(int i=0;i<32;++i) assert(src.cached_frame[allocated+i]==0xa5);
    }
    assert(fetch_count==(8*frame_samples+fetch_size-1)/fetch_size);
    free(src.cached_frame);
}
int main(void)
{
    run_case(160,512,160); run_case(160,512,320); run_case(256,512,320); run_case(512,512,320); run_case(512,160,320);
    puts("PASS: actual patched PCM cache preserves every sample/PTS for feed160-fetch512, equal chunks and smaller fetch; guards intact");
}
