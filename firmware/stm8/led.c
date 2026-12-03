#include "led.h"
#include "stm8s103.h"

/*
 * PB5 is a true open-drain pin on STM8S103F3P6 (it cannot drive high).
 * LED: anode to VCC via resistor, cathode to PB5 -> active level is LOW.
 * ODR = 1 releases the pin (LED off), ODR = 0 sinks current (LED on).
 */

void led_init(void)
{
    SET_BITS(PB_ODR, PIN5_MASK);        /* LED off before the output is enabled */
    CLR_BITS(PB_CR1, PIN5_MASK);        /* true open-drain: CR1 has no effect */
    CLR_BITS(PB_CR2, PIN5_MASK);        /* slow edge */
    SET_BITS(PB_DDR, PIN5_MASK);        /* output */
}

void led_set(uint8_t on)
{
    if (on != 0U)
    {
        CLR_BITS(PB_ODR, PIN5_MASK);
    }
    else
    {
        SET_BITS(PB_ODR, PIN5_MASK);
    }
}
