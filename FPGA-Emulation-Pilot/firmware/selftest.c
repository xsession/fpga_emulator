/* Self-test of the processor in the FPGA. Every byte received goes into a state through one of four jobs, and one byte
 * made of the whole state comes back, so a wrong instruction, memory cell or wire shows in every later reply.
 * The replies depend on the bytes sent only; the LEDs show the state's lowest bits. */
#include "riscv_soc.h"

static uint32_t state = 0x12345678;
static uint8_t list[24];
static const char words[4][6] = {"fpga", "riscv", "renod", "chip"};

static uint32_t checksum(uint32_t crc, const uint8_t *data, unsigned length)
{
    while (length--) {
        crc ^= *data++;
        for (int bit = 0; bit < 8; bit++)
            crc = crc & 1 ? crc >> 1 ^ 0xEDB88320u : crc >> 1;
    }
    return crc;
}

/* Insert into a sorted list, then sum it with signed weights: byte loads and stores, signed and unsigned branches. */
static uint32_t job_sort(uint8_t value)
{
    int at = sizeof(list) - 1;
    int32_t sum = 0;
    while (at > 0 && list[at - 1] > value) {
        list[at] = list[at - 1];
        at--;
    }
    list[at] = value;
    for (unsigned i = 0; i < sizeof(list); i++)
        sum += (int8_t)list[i] * (int32_t)(i - 11);
    return (uint32_t)sum;
}

/* Multiply and divide, signed and unsigned, with the high half of the product. */
static uint32_t job_arithmetic(uint8_t value)
{
    uint64_t wide = (uint64_t)state * (0x9E3779B9u + value);
    int32_t quotient = (int32_t)state / (value - 300);
    return (uint32_t)(wide >> 32) ^ (uint32_t)wide ^ (uint32_t)quotient ^ state % (value + 7u);
}

static uint32_t job_checksum(uint8_t value)
{
    return checksum(~value, (const uint8_t *)words[value & 3], 5);
}

static uint32_t greatest_common_divisor(uint32_t a, uint32_t b)
{
    return b ? greatest_common_divisor(b, a % b) : a;
}

static uint32_t job_recursion(uint8_t value)
{
    return greatest_common_divisor(state | 1, (value + 1u) * 2520u) + (state >> (value & 31)) + (uint32_t)((int32_t)state >> (value >> 4));
}

static uint32_t (*const jobs[4])(uint8_t) = {job_sort, job_arithmetic, job_checksum, job_recursion};

int main(void)
{
    for (;;) {
        uint8_t value = get();
        state = (state << 1 | state >> 31) + (jobs[(value ^ state) & 3](value) ^ value);
        state = checksum(state, (const uint8_t *)&state, 4);
        LEDS = state;
        put((char)(state ^ state >> 8 ^ state >> 16 ^ state >> 24));
    }
}
