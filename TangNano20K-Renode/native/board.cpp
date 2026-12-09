#include "Vboard_top.h"
#include "spi.hpp"
#include "rgb_lcd.hpp"
#include "i2s.hpp"
#include "verilated_vcd_c.h"

#include <array>
#include <deque>
#include <memory>

namespace {
constexpr uint32_t clock_hz = 27'000'000;
constexpr uint32_t half_clock_hz = clock_hz * 2;
constexpr unsigned uart_divider = 234;

struct Uart {
    bool advance_input()
    {
        if (tx_ticks == 0) {
            if (tx_bits == 0) {
                if (to_fpga.empty()) return true;
                tx_shift = 0x200 | uint16_t(to_fpga.front()) << 1;
                to_fpga.pop_front();
                tx_bits = 10;
            }
            tx_level = tx_shift & 1;
            tx_shift >>= 1;
            --tx_bits;
            tx_ticks = uart_divider;
        }
        --tx_ticks;
        return tx_level;
    }

    void sample_output(bool level)
    {
        if (rx_ticks == 0 && rx_index == 0) {
            if (previous_level && !level) {
                rx_index = 1;
                rx_ticks = uart_divider / 2;
                rx_shift = 0;
            }
        } else if (--rx_ticks == 0) {
            if (rx_index == 1 && level) {
                rx_index = 0;
            } else if (rx_index == 10) {
                if (level && from_fpga.size() < capacity) from_fpga.push_back(rx_shift);
                else ++errors;
                rx_index = 0;
            } else {
                if (rx_index >= 2 && level) rx_shift |= uint8_t(1u << (rx_index - 2));
                ++rx_index;
                rx_ticks = uart_divider;
            }
        }
        previous_level = level;
    }

    static constexpr size_t capacity = 4096;
    std::deque<uint8_t> to_fpga, from_fpga;
    uint32_t errors = 0;
    unsigned tx_ticks = 0, tx_bits = 0, rx_ticks = 0, rx_index = 0;
    uint16_t tx_shift = 0;
    uint8_t rx_shift = 0;
    bool tx_level = true, previous_level = true;
};

struct AuxClock {
    void advance()
    {
        phase += frequency * 2;
        if (phase >= half_clock_hz) {
            phase -= half_clock_hz;
            level = !level;
        }
    }

    uint32_t frequency = 0, phase = 0;
    bool level = false;
};

struct Board {
    explicit Board(const char* wave)
    {
        context.threads(1);
        context.traceEverOn(wave && *wave);
        top = std::make_unique<Vboard_top>(&context);
        external.fill(-1);
        for (auto pin : {15, 16, 17, 18, 19, 20, 52, 53, 57, 60, 62, 63, 70, 80, 81, 82, 84, 85})
            set_pin(pull, pin, true);
        if (wave && *wave) {
            trace = std::make_unique<VerilatedVcdC>();
            top->trace(trace.get(), 99);
            trace->open(wave);
            if (!trace->isOpen()) throw std::runtime_error("Cannot open waveform");
        }
        reset();
    }

    ~Board()
    {
        top->final();
        if (trace) trace->close();
    }

    void reset()
    {
        uart = Uart{};
        flash_wire.reset();
        sd_wire.reset();
        flash.begin();
        sd.begin();
        flash_miso = sd_miso = true;
        collision = false;
        ws_previous = false;
        ws_bits = 0;
        ws_shift = ws_rgb = 0;
        ws_high = ws_low = 0;
        ws_valid = false;
        lcd.reset();
        i2s.reset();
        top->sim_reset = 1;
        advance(2);
        top->sim_reset = 0;
        virtual_cycles = 0;
    }

    void advance(uint32_t cycles)
    {
        for (uint32_t i = 0; i < cycles; ++i) {
            const bool serial = uart.advance_input();
            half_step(false, serial);
            half_step(true, serial);
            uart.sample_output(pin(69) || !pin_value(top->enable, 69));
        }
        virtual_cycles += cycles;
    }

    bool pin(int number) const { return pin_value(top->pads, number); }

    void half_step(bool clock, bool serial)
    {
        for (auto& aux : clocks) aux.advance();
        std::array<uint32_t, 3> input = pull;
        for (unsigned word = 0; word < 3; ++word) {
            // In the absence of an external driver, a pad sees its own output when enabled.
            input[word] = (input[word] & ~top->enable[word]) | (top->drive[word] & top->enable[word]);
        }
        apply_external(input);
        apply(input, 4, clock);
        apply(input, 70, serial);
        if (buttons[0]) apply(input, 88, true);
        if (buttons[1]) apply(input, 87, true);
        for (size_t i = 0; i < clocks.size(); ++i)
            if (clocks[i].frequency != 0) apply(input, AuxPins[i], clocks[i].level);
        if (flash_wire.selected) apply(input, 62, flash_miso);
        if (sd_wire.selected && sd_present) apply(input, 84, sd_miso);
        for (unsigned word = 0; word < 3; ++word) top->pads[word] = input[word];
        context.time((wave_ticks++ * 500000) / 27);
        top->eval();

        // Observe pads driven by this evaluation. SPI responses become stable before
        // the next sample. Designs should derive their SPI clock from the board clock.
        const bool flash_cs = output(60, true);
        const bool sd_cs = output(81, true);
        flash_miso = flash_wire.update(flash_cs, output(59), output(61), flash);
        sd_miso = sd_wire.update(sd_cs, output(83), output(82, true), sd);
        update_ws2812(output(79));
        if (lcd) {
            uint16_t pixel = 0;
            for (int bit = 0; bit < 5; ++bit) {
                if (output(42 - bit)) pixel |= uint16_t(1u << (11 + bit));
                if (output(31 - bit)) pixel |= uint16_t(1u << bit);
            }
            for (int bit = 0; bit < 6; ++bit)
                if (output(37 - bit)) pixel |= uint16_t(1u << (5 + bit));
            lcd.sample(output(77), output(26), output(48), pixel);
        }
        i2s.sample(output(56), output(55), output(54));
        if (trace) trace->dump(context.time());
    }

    static bool pin_value(const auto& words, int pin)
    {
        return (words[(pin - 1) / 32] >> ((pin - 1) % 32)) & 1;
    }

    static void set_pin(auto& words, int pin, bool value)
    {
        const auto mask = uint32_t(1) << ((pin - 1) % 32);
        auto& word = words[(pin - 1) / 32];
        word = value ? word | mask : word & ~mask;
    }

    bool output(int number, bool idle = false) const
    {
        return pin_value(top->enable, number) ? pin_value(top->drive, number) : idle;
    }

    void apply(auto& input, int number, bool value)
    {
        if (pin_value(top->enable, number) && pin_value(top->drive, number) != value)
            collision = true;
        set_pin(input, number, value);
    }

    void drive(int pin, int value)
    {
        external[pin] = int8_t(value);
        for (unsigned word = 0; word < 3; ++word) {
            external_mask[word] = external_values[word] = 0;
        }
        for (int i = 1; i <= 88; ++i) {
            if (external[i] < 0) continue;
            set_pin(external_mask, i, true);
            set_pin(external_values, i, external[i] != 0);
        }
    }

    void apply_external(std::array<uint32_t, 3>& input)
    {
        for (unsigned word = 0; word < 3; ++word) {
            collision |= bool((top->drive[word] ^ external_values[word]) & top->enable[word] & external_mask[word]);
            input[word] = (input[word] & ~external_mask[word]) | external_values[word];
        }
    }

    void update_ws2812(bool level)
    {
        // Count half-cycles. A reset-length low latches a complete first GRB word.
        if (level && !ws_previous) ws_high = 0;
        if (!level && ws_previous) {
            if (ws_high >= 10 && ws_high <= 60 && ws_bits < 24) {
                ws_shift = (ws_shift << 1) | (ws_high >= 30);
                ++ws_bits;
            }
            ws_low = 0;
        }
        if (level) {
            if (ws_high < 61) ++ws_high;
        } else if (ws_low < 4320 && ++ws_low == 4320) {
            if (ws_bits == 24) {
                ws_rgb = ((ws_shift & 0xff00) << 8) | ((ws_shift >> 8) & 0xff00) | (ws_shift & 0xff);
                ws_valid = true;
            }
            ws_bits = 0;
            ws_shift = 0;
        }
        ws_previous = level;
    }

    static constexpr std::array<int, 3> AuxPins{10, 11, 13};
    VerilatedContext context;
    std::unique_ptr<Vboard_top> top;
    std::unique_ptr<VerilatedVcdC> trace;
    Uart uart;
    RgbLcd lcd;
    I2sCapture i2s;
    SpiNor flash;
    SdSpi sd;
    SpiWire<SpiNor> flash_wire;
    SpiWire<SdSpi> sd_wire;
    std::array<uint32_t, 3> pull{}, external_mask{}, external_values{};
    std::array<int8_t, 89> external{};
    std::array<bool, 2> buttons{};
    std::array<AuxClock, 3> clocks{};
    uint64_t wave_ticks = 0, virtual_cycles = 0;
    uint32_t ws_high = 0, ws_low = 0, ws_bits = 0, ws_shift = 0, ws_rgb = 0;
    bool flash_miso = true, sd_miso = true, sd_present = false, collision = false;
    bool ws_previous = false, ws_valid = false;
};
} // namespace

extern "C" {
uint32_t tang_abi() { return 1; }

Board* tang_create(const char* wave)
{
    try { return new Board(wave); }
    catch (...) { return nullptr; }
}

void tang_destroy(Board* board) { delete board; }
void tang_reset(Board* board) { board->reset(); }
void tang_step(Board* board, uint32_t cycles) { board->advance(cycles); }
uint64_t tang_cycles(Board* board) { return board->virtual_cycles; }
int tang_pin(Board* board, int pin) { return board->pin(pin); }
int tang_collision(Board* board) { return board->collision; }
void tang_drive(Board* board, int pin, int value) { board->drive(pin, value); }
void tang_button(Board* board, int index, int value) { board->buttons[index] = value != 0; }
void tang_clock(Board* board, int index, uint32_t frequency) { board->clocks[index] = AuxClock{frequency}; }

int tang_leds(Board* board)
{
    unsigned leds = 0;
    for (unsigned i = 0; i < 6; ++i)
        if (!board->output(15 + i, true)) leds |= (1u << i);
    return int(leds);
}

void tang_lcd(Board* board, int width, int height, int vsync_high)
{
    board->lcd.configure(width, height, vsync_high != 0);
}

int tang_lcd_save(Board* board, const char* path) { return board->lcd.save(path); }

void tang_i2s(Board* board, uint32_t rate) { board->i2s.configure(rate); }
int tang_i2s_save(Board* board, const char* path) { return board->i2s.save(path); }

int tang_rgb(Board* board) { return board->ws_valid ? int(board->ws_rgb) : -1; }
int tang_flash_load(Board* board, const char* path) { return board->flash.load(path); }
int tang_flash_save(Board* board, const char* path) { return board->flash.save(path); }

int tang_sd_mount(Board* board, const char* path)
{
    if (!board->sd.mount(path)) return 0;
    board->sd_wire.reset();
    board->sd_present = true;
    return 1;
}

void tang_sd_eject(Board* board)
{
    board->sd.eject();
    board->sd_wire.reset();
    board->sd_present = false;
}

uint32_t tang_uart_errors(Board* board) { return board->uart.errors; }

int tang_uart_write(Board* board, int value)
{
    if (board->uart.to_fpga.size() == Uart::capacity) return 0;
    board->uart.to_fpga.push_back(uint8_t(value));
    return 1;
}

int tang_uart_read(Board* board)
{
    if (board->uart.from_fpga.empty()) return -1;
    const auto value = board->uart.from_fpga.front();
    board->uart.from_fpga.pop_front();
    return value;
}
}
