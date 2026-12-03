#include "uart.h"
#include "stm8s103.h"

#define TX_BUF_SIZE  128U              /* must be a power of two, <= 128 */
#define TX_BUF_MASK  (TX_BUF_SIZE - 1U)

#define RX_BUF_SIZE  8U                /* must be a power of two */
#define RX_BUF_MASK  (RX_BUF_SIZE - 1U)

/* 16 MHz / 115200 = 138.9 -> 139 = 0x08B; BRR2 must be written before BRR1 */
#define UART_BRR1_VAL  0x08U
#define UART_BRR2_VAL  0x0BU

static uint8_t s_tx_buf[TX_BUF_SIZE];
static volatile uint8_t s_tx_head;   /* written by main only */
static volatile uint8_t s_tx_tail;   /* written by ISR only  */

static uint8_t s_rx_buf[RX_BUF_SIZE];
static volatile uint8_t s_rx_head;   /* written by ISR only  */
static volatile uint8_t s_rx_tail;   /* written by main only */

void uart_init(void)
{
    SET_BITS(CLK_PCKENR1, PCKEN1_UART1);

    /* PD5 (TX): push-pull output */
    SET_BITS(PD_DDR, PIN5_MASK);
    SET_BITS(PD_CR1, PIN5_MASK);

    /* PD6 (RX): input with pull-up, no external interrupt */
    CLR_BITS(PD_DDR, PIN6_MASK);
    SET_BITS(PD_CR1, PIN6_MASK);
    CLR_BITS(PD_CR2, PIN6_MASK);

    UART1_CR1  = 0x00U;                 /* 8N1 */
    UART1_CR3  = 0x00U;                 /* 1 stop bit */
    UART1_BRR2 = UART_BRR2_VAL;
    UART1_BRR1 = UART_BRR1_VAL;

    /* transmitter + receiver on, RX interrupt on, TX interrupt off */
    UART1_CR2  = (uint8_t)(UART1_CR2_TEN | UART1_CR2_REN | UART1_CR2_RIEN);
}

uint8_t uart_write(const uint8_t *data, uint8_t len)
{
    uint8_t head = s_tx_head;
    uint8_t free_space = (uint8_t)((uint8_t)(s_tx_tail - head - 1U) & TX_BUF_MASK);
    uint8_t result = 0U;
    uint8_t i;

    if (len <= free_space)
    {
        for (i = 0U; i < len; i++)
        {
            s_tx_buf[head] = data[i];
            head = (uint8_t)((head + 1U) & TX_BUF_MASK);
        }
        s_tx_head = head;                           /* publish data first */
        SET_BITS(UART1_CR2, UART1_CR2_TIEN);        /* then enable TXE IRQ */
        result = 1U;
    }

    return result;
}

uint8_t uart_read(uint8_t *byte)
{
    uint8_t tail = s_rx_tail;
    uint8_t result = 0U;

    if (tail != s_rx_head)
    {
        *byte = s_rx_buf[tail];
        s_rx_tail = (uint8_t)((tail + 1U) & RX_BUF_MASK);
        result = 1U;
    }

    return result;
}

void uart_tx_isr(void)
{
    uint8_t tail = s_tx_tail;

    if (tail != s_tx_head)
    {
        UART1_DR = s_tx_buf[tail];
        s_tx_tail = (uint8_t)((tail + 1U) & TX_BUF_MASK);
    }
    else
    {
        CLR_BITS(UART1_CR2, UART1_CR2_TIEN);
    }
}

void uart_rx_isr(void)
{
    uint8_t status = UART1_SR;          /* SR read followed by DR read clears RXNE/OR */
    uint8_t data   = UART1_DR;
    uint8_t head   = s_rx_head;
    uint8_t next   = (uint8_t)((head + 1U) & RX_BUF_MASK);

    /* drop bytes with parity/framing/noise/overrun errors and on buffer full */
    if (((status & UART1_SR_ERR_MASK) == 0U) && (next != s_rx_tail))
    {
        s_rx_buf[head] = data;
        s_rx_head = next;
    }
}
