#include "adc.h"
#include "stm8s103.h"

#define ADC_WAKEUP_LOOPS   200U
#define ADC_EOC_TIMEOUT    1000U

void adc_init(void)
{
    volatile uint8_t wait = (uint8_t)ADC_WAKEUP_LOOPS;

    SET_BITS(CLK_PCKENR2, PCKEN2_ADC);

    /* PD2, PD3: floating inputs, no interrupt */
    CLR_BITS(PD_DDR, (PIN2_MASK | PIN3_MASK));
    CLR_BITS(PD_CR1, (PIN2_MASK | PIN3_MASK));
    CLR_BITS(PD_CR2, (PIN2_MASK | PIN3_MASK));

    /* Disable Schmitt triggers on AIN3, AIN4 (lower leakage / better accuracy) */
    ADC_TDRH = 0x00U;
    ADC_TDRL = (uint8_t)((1U << ADC_CH_PD2) | (1U << ADC_CH_PD3));

    ADC_CR2 = ADC_CR2_ALIGN;                          /* right aligned */
    ADC_CR3 = 0x00U;
    ADC_CR1 = (uint8_t)(ADC_CR1_SPSEL8 | ADC_CR1_ADON); /* wake up ADC */

    while (wait > 0U)                                 /* tSTAB delay */
    {
        wait--;
    }
}

uint8_t adc_read(uint8_t channel, uint16_t *value)
{
    uint16_t guard = ADC_EOC_TIMEOUT;
    uint8_t  lo;
    uint8_t  hi;
    uint8_t  result = 0U;

    ADC_CSR = channel;                                   /* select channel, clear EOC */
    ADC_CR1 = (uint8_t)(ADC_CR1_SPSEL8 | ADC_CR1_ADON);  /* 2nd write starts conversion */

    while (((ADC_CSR & ADC_CSR_EOC) == 0U) && (guard > 0U))
    {
        guard--;
    }

    if (guard > 0U)
    {
        lo = ADC_DRL;                 /* right-aligned: read DRL first */
        hi = ADC_DRH;
        *value = (uint16_t)(((uint16_t)hi << 8U) | (uint16_t)lo);
        result = 1U;
    }

    return result;
}
