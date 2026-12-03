#ifndef UART_H
#define UART_H

#include <stdint.h>

void    uart_init(void);
uint8_t uart_write(const uint8_t *data, uint8_t len);  /* 1 = queued, 0 = no space */
uint8_t uart_read(uint8_t *byte);                      /* 1 = byte returned, 0 = empty */

/* 1 = output allowed. 0 = output forbidden: uart_write() refuses everything
 * and data still waiting in the TX buffer is discarded immediately. */
void    uart_tx_enable(uint8_t enable);
void    uart_tx_isr(void);
void    uart_rx_isr(void);

#endif /* UART_H */
