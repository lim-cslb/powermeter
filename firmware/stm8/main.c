#include <stdint.h>
#include "stm8s103.h"
#include "uart.h"
#include "adc.h"
#include "signal.h"
#include "led.h"

#define SAMPLE_PERIOD_MS   2U          /* 500 Hz */
#define LINE_LEN_STREAM    18U         /* "TTTTTTTT,AAA,BBB\r\n" */
#define LINE_LEN_FREQ      18U         /* "TTTTTTTT,AAA,FFF\r\n" */
#define ADC_ERROR_VALUE    0xFFFU
#define SIGNAL_CHANNEL     ADC_CH_PD2  /* AIN3: the only channel analysed in 'F' mode */

#define HEARTBEAT_PERIOD_MS  1000U     /* LED flash period */
#define HEARTBEAT_ON_MS      100U      /* LED on time within the period */

#if (SAMPLE_PERIOD_MS < 2U)
#error "UART 115200 cannot carry 18-byte lines faster than ~640 Hz"
#endif

#if ((SAMPLE_PERIOD_MS * SIGNAL_WINDOW_SAMPLES) != 1000U)
#error "Analysis window must be exactly 1 s: fix SIGNAL_WINDOW_SAMPLES"
#endif

/* Commands (ASCII), upper and lower case accepted */
#define CMD_START_U   0x53U   /* 'S' */
#define CMD_START_L   0x73U   /* 's' */
#define CMD_STOP_U    0x45U   /* 'E' */
#define CMD_STOP_L    0x65U   /* 'e' */
#define CMD_FREQ_U    0x46U   /* 'F' */
#define CMD_FREQ_L    0x66U   /* 'f' */

/* Operating modes */
#define MODE_IDLE     0U      /* waiting for a command, ADC not running, no output */
#define MODE_STREAM   1U      /* 'S': 500 Hz stream, 2 channels */
#define MODE_FREQ     2U      /* 'F': once per second amplitude + frequency */

/* Interrupt prototypes (SDCC: vector numbers = IRQ numbers) */
void uart1_tx_isr(void) __interrupt(17);
void uart1_rx_isr(void) __interrupt(18);
void tim4_isr(void)     __interrupt(23);

static volatile uint32_t s_tick_ms;
static volatile uint32_t s_sample_ts;
static volatile uint8_t  s_sample_pending;
static volatile uint8_t  s_ts_reset;       /* main -> ISR: restart time base */
static volatile uint8_t  s_overrun_cnt;
static volatile uint16_t s_hb_phase;       /* 0..HEARTBEAT_PERIOD_MS-1, never reset */
static uint8_t           s_phase;
static uint8_t           s_mode;

static const char s_hex[] = "0123456789ABCDEF";

static void clock_init(void)
{
    CLK_CKDIVR = 0x00U;                 /* HSI 16 MHz, no dividers */
}

static void timebase_init(void)
{
    SET_BITS(CLK_PCKENR1, PCKEN1_TIM4);
    TIM4_PSCR = 7U;                     /* 16 MHz / 128 = 125 kHz */
    TIM4_ARR  = 124U;                   /* 125 counts = 1 ms */
    TIM4_EGR  = 1U;                     /* load prescaler */
    TIM4_SR   = 0U;
    TIM4_IER  = 1U;                     /* update interrupt */
    TIM4_CR1  = 1U;                     /* start */
}

static void put_hex(uint8_t *dst, uint32_t value, uint8_t digits)
{
    uint32_t v = value;
    uint8_t  i = digits;

    while (i > 0U)
    {
        i--;
        dst[i] = (uint8_t)s_hex[v & 0x0FU];
        v >>= 4U;
    }
}

static void format_stream_line(uint8_t *line, uint32_t ts, uint16_t a, uint16_t b)
{
    put_hex(&line[0], ts, 8U);
    line[8]  = (uint8_t)',';
    put_hex(&line[9], (uint32_t)a, 3U);
    line[12] = (uint8_t)',';
    put_hex(&line[13], (uint32_t)b, 3U);
    line[16] = (uint8_t)'\r';
    line[17] = (uint8_t)'\n';
}

static void format_freq_line(uint8_t *line, uint32_t ts, const signal_result_t *r)
{
    uint8_t i;

    put_hex(&line[0], ts, 8U);
    line[8] = (uint8_t)',';
    put_hex(&line[9], (uint32_t)r->amplitude, 3U);
    line[12] = (uint8_t)',';

    if (r->freq_valid != 0U)
    {
        put_hex(&line[13], (uint32_t)r->freq_hz, 3U);   /* whole Hz */
    }
    else
    {
        for (i = 13U; i < 16U; i++)
        {
            line[i] = (uint8_t)'-';             /* not measured */
        }
    }

    line[16] = (uint8_t)'\r';
    line[17] = (uint8_t)'\n';
}

static void set_mode(uint8_t new_mode)
{
    if (new_mode == MODE_IDLE)
    {
        /* E: always stops; lines already in the TX buffer drain (< 11 ms) */
        s_mode = MODE_IDLE;
    }
    else
    {
        /* S / F: always a fresh start of the requested mode (even if already
         * running), the previous mode is dropped and the timestamp restarts at 0 */
        s_ts_reset = 1U;
        s_sample_pending = 0U;
        if (new_mode == MODE_FREQ)
        {
            signal_reset();
        }
        s_mode = new_mode;
    }
}

static void handle_commands(void)
{
    uint8_t c = 0U;

    while (uart_read(&c) != 0U)
    {
        switch (c)
        {
            case CMD_START_U:
            case CMD_START_L:
                set_mode(MODE_STREAM);
                break;

            case CMD_STOP_U:
            case CMD_STOP_L:
                set_mode(MODE_IDLE);
                break;

            case CMD_FREQ_U:
            case CMD_FREQ_L:
                if (s_mode == MODE_IDLE)
                {
                    set_mode(MODE_FREQ);    /* idle -> amplitude/frequency once per second */
                }
                else
                {
                    set_mode(MODE_IDLE);    /* any active output (stream or freq) -> all off */
                }
                break;

            default:
                break;                      /* ignore everything else */
        }
    }
}

static void process_stream(uint32_t ts)
{
    uint8_t  line[LINE_LEN_STREAM];
    uint16_t adc_a = 0U;
    uint16_t adc_b = 0U;

    if (adc_read(ADC_CH_PD2, &adc_a) == 0U)
    {
        adc_a = ADC_ERROR_VALUE;
    }
    if (adc_read(ADC_CH_PD3, &adc_b) == 0U)
    {
        adc_b = ADC_ERROR_VALUE;
    }

    format_stream_line(line, ts, adc_a, adc_b);
    (void)uart_write(line, (uint8_t)LINE_LEN_STREAM);
}

static void process_freq(uint32_t ts)
{
    uint8_t         line[LINE_LEN_FREQ];
    uint16_t        sample = 0U;
    signal_result_t res;

    res.amplitude  = 0U;
    res.freq_hz    = 0U;
    res.freq_valid = 0U;

    if (adc_read(SIGNAL_CHANNEL, &sample) != 0U)    /* failed conversions are skipped */
    {
        if (signal_feed(sample, ts, &res) != 0U)
        {
            format_freq_line(line, ts, &res);
            (void)uart_write(line, (uint8_t)LINE_LEN_FREQ);
        }
    }
}

static void heartbeat(void)
{
    uint16_t a;
    uint16_t b;

    do                                  /* 16-bit value shared with the ISR: read until stable */
    {
        a = s_hb_phase;
        b = s_hb_phase;
    } while (a != b);

    if (a < HEARTBEAT_ON_MS)
    {
        led_set(1U);
    }
    else
    {
        led_set(0U);
    }
}

int main(void)
{
    uint32_t ts;

    s_mode = MODE_IDLE;

    clock_init();
    led_init();
    uart_init();
    adc_init();
    timebase_init();
    ENABLE_IRQ();

    for (;;)
    {
        heartbeat();                    /* LED stops blinking if this loop hangs */
        handle_commands();

        if (s_sample_pending != 0U)
        {
            ts = s_sample_ts;           /* ISR does not touch it while pending == 1 */
            s_sample_pending = 0U;

            if (s_mode == MODE_STREAM)
            {
                process_stream(ts);
            }
            else if (s_mode == MODE_FREQ)
            {
                process_freq(ts);
            }
            else
            {
                /* MODE_IDLE: samples are discarded, ADC is not started */
            }
        }
    }
}

void uart1_tx_isr(void) __interrupt(17)
{
    uart_tx_isr();
}

void uart1_rx_isr(void) __interrupt(18)
{
    uart_rx_isr();
}

void tim4_isr(void) __interrupt(23)
{
    TIM4_SR = 0U;                       /* clear UIF */

    s_hb_phase++;                       /* LED time base, independent of timestamp resets */
    if (s_hb_phase >= HEARTBEAT_PERIOD_MS)
    {
        s_hb_phase = 0U;
    }

    if (s_ts_reset != 0U)
    {
        s_ts_reset = 0U;
        s_tick_ms = 0U;
        s_phase = 0U;
        s_sample_pending = 0U;
    }

    s_tick_ms++;
    s_phase++;

    if (s_phase >= SAMPLE_PERIOD_MS)
    {
        s_phase = 0U;
        if (s_sample_pending == 0U)
        {
            s_sample_ts = s_tick_ms;
            s_sample_pending = 1U;
        }
        else
        {
            s_overrun_cnt++;            /* main loop was too slow */
        }
    }
}
