#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "esp_afe_config.h"

afe_config_t *__wrap_afe_config_init(const char *,srmodel_list_t *,afe_type_t,afe_mode_t);
void stackchan_afe_set_human_call(bool);
static afe_config_t config;
static afe_type_t called_type;
static afe_mode_t called_mode;
static const char *called_format;
static srmodel_list_t *called_models;
static bool fail_alloc;

afe_config_t *__real_afe_config_init(const char *format,srmodel_list_t *models,afe_type_t type,afe_mode_t mode)
{
    called_type=type; called_mode=mode; called_format=format; called_models=models;
    return fail_alloc ? NULL : &config;
}

static void reset(void)
{
    config=(afe_config_t){.aec_init=false,.ns_init=false,.agc_init=true,.vad_init=true,
        .wakenet_init=true,.se_init=true,.aec_mode=9,.aec_nlp_level=9,.afe_ns_mode=9,
        .aec_filter_length=4,.afe_perferred_core=1,.afe_linear_gain=1.25f,.ns_model_name="old"};
    fail_alloc=false;
}

int main(void)
{
    // Default/AI mode is exactly the proven SDK profile, even for MR input.
    reset(); afe_config_t ai_before=config;
    __wrap_afe_config_init("MR",NULL,AFE_TYPE_SR,AFE_MODE_LOW_COST);
    assert(!memcmp(&config,&ai_before,sizeof(config)) && called_type==AFE_TYPE_SR);
    stackchan_afe_set_human_call(true);
    reset(); srmodel_list_t models={.marker=123};
    assert(__wrap_afe_config_init("MR",&models,AFE_TYPE_SR,AFE_MODE_LOW_COST)==&config);
    assert(called_type==AFE_TYPE_FD && called_mode==AFE_MODE_LOW_COST && called_models==&models);
    assert(config.aec_init && config.aec_mode==AEC_MODE_FD_LOW_COST && config.aec_nlp_level==AEC_NLP_LEVEL_AGGR);
    assert(config.ns_init && config.afe_ns_mode==AFE_NS_MODE_WEBRTC && config.ns_model_name==NULL);
    assert(!config.agc_init && !config.vad_init && !config.wakenet_init && !config.se_init);
    assert(config.aec_filter_length==4 && config.afe_linear_gain==1.25f && config.afe_perferred_core==1);
    const char *formats[]={NULL,"","MMR","RM","mr","MR"};
    for(unsigned i=0;i<sizeof(formats)/sizeof(formats[0]);++i) {
        reset(); afe_config_t before=config;
        afe_type_t type=i==5?AFE_TYPE_FD:AFE_TYPE_SR;
        assert(__wrap_afe_config_init(formats[i],NULL,type,AFE_MODE_LOW_COST)==&config);
        assert(!memcmp(&config,&before,sizeof(config)) && called_type==type && called_format==formats[i]);
    }
    reset(); afe_config_t before=config;
    __wrap_afe_config_init("MR",NULL,AFE_TYPE_SR,AFE_MODE_HIGH_PERF);
    assert(!memcmp(&config,&before,sizeof(config)) && called_mode==AFE_MODE_HIGH_PERF);
    reset(); fail_alloc=true;
    assert(__wrap_afe_config_init("MR",NULL,AFE_TYPE_SR,AFE_MODE_LOW_COST)==NULL);
    stackchan_afe_set_human_call(false);
    reset(); ai_before=config;
    __wrap_afe_config_init("MR",NULL,AFE_TYPE_SR,AFE_MODE_LOW_COST);
    assert(!memcmp(&config,&ai_before,sizeof(config)) && called_type==AFE_TYPE_SR);
    puts("PASS: AI/human/AI profile separation, MR/SR/low-cost guard, profile fields, preserved scheduler/filter/gain, passthrough, allocation failure");
}
