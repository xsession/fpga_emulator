/* A small monitor for the processor in the FPGA; talk to it at 115200 baud.
 * help, led N, peek ADDRESS, poke ADDRESS VALUE, primes N, cycles */
#include "riscv_soc.h"

static void print(const char *text)
{
    while (*text) {
        if (*text == '\n')
            put('\r');
        put(*text++);
    }
}

static void number(uint32_t value, unsigned base)
{
    char digits[10];
    int count = 0;
    do {
        digits[count++] = "0123456789abcdef"[value % base];
        value /= base;
    } while (value);
    while (count)
        put(digits[--count]);
}

static const char *word(const char *text, const char *wanted)
{
    while (*wanted && *text == *wanted) {
        text++;
        wanted++;
    }
    return *wanted || (*text && *text != ' ') ? 0 : text;
}

/* Decimal, or hexadecimal after 0x; moves the text on. */
static uint32_t value(const char **text)
{
    uint32_t result = 0, base = 10;
    const char *at = *text;
    while (*at == ' ')
        at++;
    if (at[0] == '0' && (at[1] | 32) == 'x') {
        base = 16;
        at += 2;
    }
    for (;; at++) {
        uint32_t digit = *at >= '0' && *at <= '9' ? *at - '0' : (*at | 32) >= 'a' && (*at | 32) <= 'f' ? (*at | 32) - 'a' + 10 : 99;
        if (digit >= base)
            break;
        result = result * base + digit;
    }
    *text = at;
    return result;
}

static void command(const char *line)
{
    const char *rest;
    if (!*line)
        return;
    if (word(line, "help"))
        print("help, led N, peek ADDRESS, poke ADDRESS VALUE, primes N, cycles\n");
    else if ((rest = word(line, "led")))
        LEDS = value(&rest);
    else if ((rest = word(line, "peek"))) {
        print("0x");
        number(REGISTER(value(&rest) & ~3u), 16);
        print("\n");
    } else if ((rest = word(line, "poke"))) {
        uint32_t address = value(&rest) & ~3u;
        REGISTER(address) = value(&rest);
    } else if ((rest = word(line, "primes"))) {
        uint32_t limit = value(&rest), count = 0;
        for (uint32_t n = 2; n < limit; n++) {
            uint32_t d = 2;
            while (d * d <= n && n % d)
                d++;
            count += d * d > n;
        }
        number(count, 10);
        print("\n");
    } else if (word(line, "cycles")) {
        number(CYCLES, 10);
        print("\n");
    } else
        print("unknown command, try help\n");
}

int main(void)
{
    char line[64];
    unsigned length = 0;
    print("RISC-V in the FPGA\n> ");
    for (;;) {
        char c = (char)get();
        if (c == '\r' || c == '\n') {
            print("\n");
            line[length] = 0;
            command(line);
            length = 0;
            print("> ");
        } else if ((c == 8 || c == 127) && length) {
            length--;
            print("\b \b");
        } else if (c >= ' ' && length < sizeof(line) - 1) {
            line[length++] = c;
            put(c);
        }
    }
}
