#include <stdbool.h>
#include <stdint.h>

#define MMIO32(address) (*(volatile uint32_t *)(address))
#define FPGA_BASE UINT32_C(0x60000000)
#define FPGA_CONTROL MMIO32(FPGA_BASE + 0x00u)
#define FPGA_STATUS MMIO32(FPGA_BASE + 0x04u)
#define FPGA_ARGUMENT MMIO32(FPGA_BASE + 0x08u)
#define FPGA_RESULT MMIO32(FPGA_BASE + 0x0Cu)
#define FPGA_IRQ_STATUS MMIO32(FPGA_BASE + 0x10u)
#define FPGA_ID MMIO32(FPGA_BASE + 0x14u)
#define FPGA_ATTEMPTS MMIO32(FPGA_BASE + 0x18u)

#define USART_SR MMIO32(0x40004400u)
#define USART_DR MMIO32(0x40004404u)
#define USART_BRR MMIO32(0x40004408u)
#define USART_CR1 MMIO32(0x4000440Cu)
#define SYST_CSR MMIO32(0xE000E010u)
#define SYST_RVR MMIO32(0xE000E014u)
#define SYST_CVR MMIO32(0xE000E018u)
#define SYST_COUNTFLAG (1u << 16)
#define NVIC_ENABLE MMIO32(0xE000E100u)

enum {
    ControlRestart = 1u,
    ControlSubmit = 2u,
    InitReleased = 1u << 0,
    Done = 1u << 1,
    ConfigurationError = 1u << 2,
    Busy = 1u << 3,
    StartupDeadlineMs = 8u,
    CommandDeadlineMs = 3u,
    MaxAttempts = 2u,
    FpgaIrq = 1u << 6,
};

enum StartupResult { Ready, Rejected, TimedOut };
enum ExchangeResult { Completed, Interrupted, Failed };

static volatile uint32_t irq_count;
static volatile uint32_t irq_response;
static volatile bool unexpected_irq;

void FPGA_IRQHandler(void)
{
    if (!(FPGA_IRQ_STATUS & 1u)) {
        unexpected_irq = true;
        return;
    }
    const uint32_t status = FPGA_STATUS;
    const uint32_t response = FPGA_RESULT;
    FPGA_IRQ_STATUS = 1u;
    if ((status & (Done | Busy)) != Done) {
        unexpected_irq = true;
        return;
    }
    irq_response = response;
    ++irq_count;
}

static void put_string(const char *text)
{
    while (*text) {
        while (!(USART_SR & (1u << 7))) {
        }
        USART_DR = (uint32_t)(unsigned char)*text++;
    }
}

static void put_hex(uint32_t value)
{
    static const char digits[] = "0123456789ABCDEF";
    for (unsigned shift = 32; shift > 0;) {
        shift -= 4;
        while (!(USART_SR & (1u << 7))) {
        }
        USART_DR = (uint32_t)digits[(value >> shift) & 0xFu];
    }
}

static enum StartupResult wait_for_startup(void)
{
    SYST_CVR = 0u;
    for (unsigned elapsed = 0;;) {
        const uint32_t status = FPGA_STATUS;
        if (status & ConfigurationError) {
            return Rejected;
        }
        if ((status & (InitReleased | Done)) == (InitReleased | Done)) {
            return Ready;
        }
        if ((SYST_CSR & SYST_COUNTFLAG) && ++elapsed >= StartupDeadlineMs) {
            return TimedOut;
        }
    }
}

static bool start_fpga(void)
{
    for (unsigned attempt = 1; attempt <= MaxAttempts; ++attempt) {
        FPGA_CONTROL = ControlRestart;
        const enum StartupResult result = wait_for_startup();
        if (result == Ready) {
            put_string("FPGA READY attempts=0x");
            put_hex(FPGA_ATTEMPTS);
            put_string("\r\n");
            return true;
        }
        put_string(result == Rejected ? "FPGA CONFIG ERROR\r\n" : "FPGA STARTUP TIMEOUT\r\n");
        if (attempt < MaxAttempts) {
            put_string("FPGA RETRY\r\n");
        }
    }
    return false;
}

static enum ExchangeResult exchange(uint32_t argument, uint32_t expected_response)
{
    const uint32_t initial_irq_count = irq_count;
    FPGA_ARGUMENT = argument;
    FPGA_CONTROL = ControlSubmit;
    SYST_CVR = 0u;
    for (unsigned elapsed = 0; irq_count == initial_irq_count;) {
        if (unexpected_irq) {
            return Failed;
        }
        if (!(FPGA_STATUS & Done)) {
            if (FPGA_IRQ_STATUS || FPGA_RESULT || FPGA_ARGUMENT || (FPGA_STATUS & Busy)) {
                return Failed;
            }
            put_string("FPGA COMMAND INTERRUPTED\r\n");
            return Interrupted;
        }
        if ((SYST_CSR & SYST_COUNTFLAG) && ++elapsed >= CommandDeadlineMs) {
            put_string("COMMAND TIMEOUT\r\n");
            return Failed;
        }
    }
    put_string("FPGA IRQ HANDLED\r\n");
    const uint32_t response = irq_response;
    put_string("FPGA RESPONSE 0x");
    put_hex(response);
    put_string("\r\n");
    return response == expected_response && irq_count == initial_irq_count + 1u &&
        !unexpected_irq && !(FPGA_IRQ_STATUS & 1u) ? Completed : Failed;
}

static bool exchange_with_recovery(void)
{
    const enum ExchangeResult result = exchange(UINT32_C(0x12345678), UINT32_C(0xB7910C22));
    if (result == Interrupted) {
        return start_fpga() &&
            exchange(UINT32_C(0x0F0FF00F), UINT32_C(0xAAAAAA55)) == Completed;
    }
    return result == Completed;
}

int main(void)
{
    USART_BRR = 0x139u;
    USART_CR1 = (1u << 13) | (1u << 3);
    SYST_RVR = 72000u - 1u;
    SYST_CVR = 0u;
    SYST_CSR = (1u << 2) | 1u;
    NVIC_ENABLE = FpgaIrq;

    put_string("SPARTAN6 LAB HOST\r\n");
    if (FPGA_ID != UINT32_C(0x53364C42)) {
        put_string("LAB-FAIL wrong FPGA identity\r\n");
    } else if (!start_fpga()) {
        put_string("LAB-FAIL startup retry limit reached\r\n");
    } else if (!exchange_with_recovery()) {
        put_string("LAB-FAIL transaction\r\n");
    } else {
        put_string("LAB-OK\r\n");
    }

    SYST_CSR = 0u;
    for (;;) {
        __asm__ volatile ("wfi");
    }
}
