#include <cstdint>
#include "Vfpga.h"

struct Replay
{
    VerilatedContext context;
    Vfpga fpga{&context};
    uint64_t cycles = 0;
    uint64_t led0_high_cycles = 0;

    Replay()
    {
        fpga.clk = 0;
        fpga.reset_n = 1;
        fpga.eval();
        reset(true);
    }

    void reset(bool asserted)
    {
        fpga.reset_n = !asserted;
        fpga.eval();
    }

    void step(uint32_t count)
    {
        for (uint32_t i = 0; i < count; ++i) {
            fpga.clk = 0;
            fpga.eval();
            fpga.clk = 1;
            fpga.eval();
            led0_high_cycles += fpga.led & 1;
        }
        cycles += count;
    }

    ~Replay() { fpga.final(); }
};

extern "C" {
Replay* s6_create()
{
    try { return new Replay; }
    catch (...) { return nullptr; }
}

void s6_destroy(Replay* model) { delete model; }
void s6_reset(Replay* model, int asserted) { model->reset(asserted != 0); }
void s6_step(Replay* model, uint32_t count) { model->step(count); }
uint64_t s6_cycles(Replay* model) { return model->cycles; }
uint32_t s6_leds(Replay* model) { return model->fpga.led; }
uint64_t s6_led0_high_cycles(Replay* model) { return model->led0_high_cycles; }
}
