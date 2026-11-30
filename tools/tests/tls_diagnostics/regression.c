#include <assert.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include "stackchan_tls_diagnostics.c"

static int task_one, task_two;
static TaskHandle_t task = &task_one;
static int64_t now_us;
static unsigned log_calls;
static char logs[16384];
static int threshold;
static test_debug_callback callback;
static void *callback_context;

TaskHandle_t xTaskGetCurrentTaskHandle(void) { return task; }
int64_t esp_timer_get_time(void) { return now_us; }
void mbedtls_debug_set_threshold(int value) { threshold = value; }
void mbedtls_ssl_conf_dbg(mbedtls_ssl_config *config, test_debug_callback value, void *context)
{ (void)config; callback = value; callback_context = context; }
void test_log(const char *format, ...)
{
    va_list args; va_start(args, format);
    size_t used = strlen(logs);
    int n = vsnprintf(logs + used, sizeof(logs) - used, format, args);
    va_end(args);
    assert(n >= 0 && (size_t)n < sizeof(logs) - used);
    ++log_calls;
}
static void emit(int level, const char *message)
{ callback(callback_context, level, "SENSITIVE_FILE", 123, message); }

int main(void)
{
    mbedtls_ssl_config config = {0};
    __wrap_mbedtls_esp_enable_debug_log(&config, 4);
    assert(threshold == 2 && callback == filtered_debug && callback_context == NULL);
    emit(2, "client state: MBEDTLS_SSL_SERVER_HELLO\n");
    assert(log_calls == 0); // No current control request.
    now_us = 1000000;
    stackchan_tls_diagnostics_begin(7);
    const char *unknown[] = {
        "SENSITIVE client state: MBEDTLS_SSL_SERVER_HELLO\n",
        "client state: MBEDTLS_SSL_SERVER_HELLO SENSITIVE\n",
        "client state: MBEDTLS_SSL_SERVER_HELLO\nSENSITIVE\n",
        "0x123: 0x456: client state: MBEDTLS_SSL_SERVER_HELLO\n",
        "0x12345678901234567: client state: MBEDTLS_SSL_SERVER_HELLO\n",
        "0x: client state: MBEDTLS_SSL_SERVER_HELLO\n",
        "0xSECRET: client state: MBEDTLS_SSL_SERVER_HELLO\n",
        "client state: MBEDTLS_SSL_SERVER_HELLO",
        "<= write client hello\n", // Queued output does not prove BIO flush.
        "master secret: SENSITIVE\n", "peer certificate: SENSITIVE\n",
        "session id: SENSITIVE\n", "handshake: done SENSITIVE\n", "", NULL,
    };
    for (unsigned i = 0; i < sizeof(unknown)/sizeof(unknown[0]); ++i) emit(2, unknown[i]);
    char huge[600]; memset(huge, 'A', sizeof(huge)); huge[598] = '\n'; huge[599] = 0;
    emit(2, huge);
    emit(3, "client state: MBEDTLS_SSL_SERVER_HELLO\n");
    emit(4, "client state: MBEDTLS_SSL_SERVER_HELLO\n");
    assert(log_calls == 0 && trace.phases == 0);
    task = &task_two;
    emit(2, "client state: MBEDTLS_SSL_SERVER_HELLO\n");
    assert(log_calls == 0);
    task = &task_one;
    emit(2, "0x1234ABCD: client state: MBEDTLS_SSL_CLIENT_HELLO\n");
    emit(2, "ssl->f_send() returned 320 (-0xfffffec0)\n");
    emit(2, "0x1234: client state: MBEDTLS_SSL_SERVER_HELLO\n");
    emit(2, "client state: MBEDTLS_SSL_SERVER_HELLO\n");
    emit(2, "in_left: 0, nb_want: 5\n");
    assert(log_calls == 2 && trace.tx_bytes == 320 && trace.rx_bytes == 0 && trace.want == 5);
    assert(trace.phase == 2 && trace.first_rx_ms == -1);
    const char *bad_numbers[] = {
        "ssl->f_recv(_timeout)() returned 2147483648 (-0x80000000)\n",
        "ssl->f_recv(_timeout)() returned -2147483649 (-0x80000001)\n",
        "ssl->f_recv(_timeout)() returned 42949672960 (-0x0)\n",
        "ssl->f_recv(_timeout)() returned 5 (-0x0005)\n",
        "ssl->f_recv(_timeout)() returned 5 (-0xfffffffb) SENSITIVE\n",
        "ssl->f_recv(_timeout)() returned 5 (-0xfffffffb)\nSENSITIVE\n",
        "in_left: -1, nb_want: 500\n", "in_left: 0, nb_want: 4294967296\n",
        "in_left: 0, nb_want: 500 SENSITIVE\n",
    };
    for (unsigned i = 0; i < sizeof(bad_numbers)/sizeof(bad_numbers[0]); ++i) emit(2, bad_numbers[i]);
    assert(trace.rx_bytes == 0 && trace.rx_calls == 0 && trace.want == 5);
    now_us += 250000;
    emit(2, "ssl->f_recv(_timeout)() returned 5 (-0xfffffffb)\n");
    emit(2, "in_left: 5, nb_want: 1500\n");
    emit(2, "ssl->f_recv(_timeout)() returned -26880 (-0x6900)\n");
    assert(trace.rx_bytes == 5 && trace.rx_calls == 2 && trace.last_recv == -26880);
    assert(trace.first_rx_ms == 250 && trace.in_left == 5 && trace.want == 1500);
    emit(2, "client state: MBEDTLS_SSL_SERVER_CERTIFICATE\n");
    assert(trace.phase == 3);
    trace.rx_bytes = UINT_MAX - 1;
    emit(2, "ssl->f_recv(_timeout)() returned 5 (-0xfffffffb)\n");
    assert(trace.rx_bytes == UINT_MAX);
    emit(2, "handshake: done\n");
    unsigned before = log_calls, received = trace.rx_bytes;
    emit(2, "ssl->f_recv(_timeout)() returned 5 (-0xfffffffb)\n");
    emit(2, "client state: MBEDTLS_SSL_HANDSHAKE_WRAPUP\n");
    assert(log_calls == before && trace.rx_bytes == received && trace.phase == 16);
    stackchan_tls_diagnostics_end();
    assert(log_calls == before + 1 && strstr(logs, "TLS summary req=7") != NULL);
    assert(strstr(logs, "SENSITIVE") == NULL && strstr(logs, "0x") == NULL);
    before = log_calls;
    emit(2, "client state: MBEDTLS_SSL_CLIENT_HELLO\n");
    assert(log_calls == before); // Scope ended/cancelled: late callback ignored.
    stackchan_tls_diagnostics_begin(8);
    emit(2, "ssl->f_recv(_timeout)() returned 5 (-0xfffffffb)\n");
    stackchan_tls_diagnostics_end();
    assert(log_calls == before); // Warm HTTP performs no handshake.
    printf("TLS diagnostic privacy, scope, phase and numeric-bound regressions passed (trace=%zu bytes)\n", sizeof(trace));
    return 0;
}
