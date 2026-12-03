#ifndef LED_H
#define LED_H

#include <stdint.h>

void led_init(void);
void led_set(uint8_t on);   /* 1 = LED on (PB5 driven low), 0 = off */

#endif /* LED_H */
