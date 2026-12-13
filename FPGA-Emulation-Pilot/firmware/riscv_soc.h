/* Registers of hdl/riscv_soc.v. */
#include <stdint.h>

#define REGISTER(address) (*(volatile uint32_t *)(address))
#define UART_DATA REGISTER(0x10000000)   /* write sends, read takes the received byte; bit 8: there was one */
#define UART_STATUS REGISTER(0x10000004) /* bit 0 received, bit 1 sending */
#define LEDS REGISTER(0x10000008)
#define CYCLES REGISTER(0x1000000C)

static inline void put(char c)
{
    while (UART_STATUS & 2) {}
    UART_DATA = (uint8_t)c;
}

static inline uint8_t get(void)
{
    while (!(UART_STATUS & 1)) {}
    return (uint8_t)UART_DATA;
}
