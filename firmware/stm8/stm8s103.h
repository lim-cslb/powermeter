#ifndef STM8S103_H
#define STM8S103_H

#include <stdint.h>

/*
 * MISRA C:2012 deviations (documented):
 *  - Rule 11.4 : integer -> pointer cast, unavoidable for memory-mapped registers.
 *  - Rule 1.2  : __interrupt / __asm__ are SDCC language extensions.
 *  - Dir  4.9  : function-like macros used for register bit manipulation.
 */

#define REG8(addr)         (*(volatile uint8_t *)(addr))

#define SET_BITS(reg, m)   ((reg) = (uint8_t)((reg) | (uint8_t)(m)))
#define CLR_BITS(reg, m)   ((reg) = (uint8_t)((reg) & (uint8_t)(~(uint8_t)(m))))

#define ENABLE_IRQ()       __asm__("rim")
#define DISABLE_IRQ()      __asm__("sim")

/* ---- GPIO port B ---- */
#define PB_ODR         REG8(0x5005U)
#define PB_DDR         REG8(0x5007U)
#define PB_CR1         REG8(0x5008U)
#define PB_CR2         REG8(0x5009U)

/* ---- GPIO port D ---- */
#define PD_DDR         REG8(0x5011U)
#define PD_CR1         REG8(0x5012U)
#define PD_CR2         REG8(0x5013U)

#define PIN2_MASK      0x04U
#define PIN3_MASK      0x08U
#define PIN5_MASK      0x20U
#define PIN6_MASK      0x40U

/* ---- CLK ---- */
#define CLK_CKDIVR     REG8(0x50C6U)
#define CLK_PCKENR1    REG8(0x50C7U)
#define CLK_PCKENR2    REG8(0x50CAU)

#define PCKEN1_UART1   0x08U
#define PCKEN1_TIM4    0x10U
#define PCKEN2_ADC     0x08U

/* ---- TIM4 ---- */
#define TIM4_CR1       REG8(0x5340U)
#define TIM4_IER       REG8(0x5343U)
#define TIM4_SR        REG8(0x5344U)
#define TIM4_EGR       REG8(0x5345U)
#define TIM4_PSCR      REG8(0x5347U)
#define TIM4_ARR       REG8(0x5348U)

/* ---- UART1 ---- */
#define UART1_SR       REG8(0x5230U)
#define UART1_DR       REG8(0x5231U)
#define UART1_BRR1     REG8(0x5232U)
#define UART1_BRR2     REG8(0x5233U)
#define UART1_CR1      REG8(0x5234U)
#define UART1_CR2      REG8(0x5235U)
#define UART1_CR3      REG8(0x5236U)

#define UART1_SR_ERR_MASK  0x0FU   /* PE | FE | NF | OR */

#define UART1_CR2_REN  0x04U
#define UART1_CR2_TEN  0x08U
#define UART1_CR2_RIEN 0x20U
#define UART1_CR2_TIEN 0x80U

/* ---- ADC1 ---- */
#define ADC_CSR        REG8(0x5400U)
#define ADC_CR1        REG8(0x5401U)
#define ADC_CR2        REG8(0x5402U)
#define ADC_CR3        REG8(0x5403U)
#define ADC_DRH        REG8(0x5404U)
#define ADC_DRL        REG8(0x5405U)
#define ADC_TDRH       REG8(0x5406U)
#define ADC_TDRL       REG8(0x5407U)

#define ADC_CSR_EOC    0x80U
#define ADC_CR1_ADON   0x01U
#define ADC_CR1_SPSEL8 0x40U   /* fADC = fMASTER / 8 = 2 MHz */
#define ADC_CR2_ALIGN  0x08U   /* right alignment */

#endif /* STM8S103_H */
