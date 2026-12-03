#ifndef ADC_H
#define ADC_H

#include <stdint.h>

#define ADC_CH_PD2  3U   /* AIN3 */
#define ADC_CH_PD3  4U   /* AIN4 */

void    adc_init(void);
uint8_t adc_read(uint8_t channel, uint16_t *value);  /* 1 = OK, 0 = timeout */

#endif /* ADC_H */
