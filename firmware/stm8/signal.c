#include "signal.h"

/*
 * Amplitude : max - min over the window.
 * Frequency : rising edges through a threshold (midpoint of the PREVIOUS window)
 *             with hysteresis (amp/4), f = (edges - 1) / (t_last - t_first),
 *             rounded to whole Hz.
 *             Needs one full window to learn the midpoint, so the first window
 *             after signal_reset() has no frequency.
 * Limits    : below Nyquist (250 Hz at 500 Hz sampling); practical < ~100 Hz.
 *             A DC shift larger than ~amp/4 between windows loses that window.
 */

#define LEVEL_LOW      0U
#define LEVEL_HIGH     1U
#define LEVEL_UNKNOWN  2U

#define MAX_EDGES      255U

static uint16_t s_min;
static uint16_t s_max;
static uint16_t s_count;
static uint16_t s_mid;
static uint16_t s_hyst;
static uint8_t  s_have_ref;
static uint8_t  s_level;
static uint8_t  s_edges;
static uint32_t s_first_ts;
static uint32_t s_last_ts;

static void window_begin(void)
{
    s_min   = 0xFFFFU;
    s_max   = 0U;
    s_count = 0U;
    s_edges = 0U;
    s_level = LEVEL_UNKNOWN;
}

static void track_edges(uint16_t sample, uint32_t ts_ms)
{
    uint16_t upper = (uint16_t)(s_mid + s_hyst);
    uint16_t lower = (uint16_t)(s_mid - s_hyst);

    if (sample > upper)
    {
        if ((s_level == LEVEL_LOW) && (s_edges < MAX_EDGES))
        {
            if (s_edges == 0U)
            {
                s_first_ts = ts_ms;
            }
            s_last_ts = ts_ms;
            s_edges++;
        }
        s_level = LEVEL_HIGH;
    }
    else if (sample < lower)
    {
        s_level = LEVEL_LOW;
    }
    else
    {
        /* inside the hysteresis band: keep the current level */
    }
}

void signal_reset(void)
{
    s_have_ref = 0U;
    window_begin();
}

uint8_t signal_feed(uint16_t sample, uint32_t ts_ms, signal_result_t *res)
{
    uint8_t  done = 0U;
    uint16_t amp;
    uint32_t span;

    if (sample < s_min)
    {
        s_min = sample;
    }
    if (sample > s_max)
    {
        s_max = sample;
    }

    if (s_have_ref != 0U)
    {
        track_edges(sample, ts_ms);
    }

    s_count++;

    if (s_count >= SIGNAL_WINDOW_SAMPLES)
    {
        amp = (uint16_t)(s_max - s_min);

        res->amplitude  = amp;
        res->freq_hz    = 0U;
        res->freq_valid = 0U;

        if ((s_have_ref != 0U) && (s_edges >= 2U) &&
            (amp >= SIGNAL_MIN_AMP) && (s_last_ts > s_first_ts))
        {
            span = s_last_ts - s_first_ts;
            res->freq_hz = (uint16_t)((((uint32_t)(s_edges - 1U) * 1000UL) + (span / 2U)) / span);
            res->freq_valid = 1U;
        }

        /* reference for the next window */
        if (amp >= SIGNAL_MIN_AMP)
        {
            s_mid      = (uint16_t)(((uint16_t)(s_min + s_max)) / 2U);
            s_hyst     = (uint16_t)(amp / 4U);
            s_have_ref = 1U;
        }
        else
        {
            s_have_ref = 0U;
        }

        window_begin();
        done = 1U;
    }

    return done;
}
