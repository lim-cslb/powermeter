#ifndef SIGNAL_H
#define SIGNAL_H

#include <stdint.h>

/* Analysis window: 500 samples at 2 ms period = 1 s. Keep in sync with SAMPLE_PERIOD_MS. */
#define SIGNAL_WINDOW_SAMPLES  500U

/* Peak-to-peak below this (ADC counts) is treated as "no signal" */
#define SIGNAL_MIN_AMP         16U

typedef struct
{
    uint16_t amplitude;   /* peak-to-peak, ADC counts (0..1023) */
    uint16_t freq_hz;     /* frequency, whole Hz (rounded), valid only if freq_valid != 0 */
    uint8_t  freq_valid;  /* 1 = frequency measured, 0 = not measured */
} signal_result_t;

void    signal_reset(void);

/* Feed one sample. Returns 1 when a window is complete and *res is filled. */
uint8_t signal_feed(uint16_t sample, uint32_t ts_ms, signal_result_t *res);

#endif /* SIGNAL_H */
