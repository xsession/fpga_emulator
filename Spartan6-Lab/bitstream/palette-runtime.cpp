#include <cstdint>
#include "Vfpga.h"

struct PaletteReplay
{
    VerilatedContext context;
    Vfpga fpga{&context};
    uint64_t cycles = 0;

    PaletteReplay()
    {
        fpga.clk = 0;
        fpga.address = 0;
        fpga.palette = 0;
        fpga.eval();
    }

    ~PaletteReplay() { fpga.final(); }
};

extern "C" {
PaletteReplay* s6_create()
{
    try { return new PaletteReplay; }
    catch (...) { return nullptr; }
}

void s6_destroy(PaletteReplay* model) { delete model; }

// The upstream ROMs register addresses and have no reset input.
void s6_reset(PaletteReplay*, int) {}

void s6_set_inputs(PaletteReplay* model, uint32_t packed)
{
    model->fpga.address = packed & 0xff;
    model->fpga.palette = (packed >> 8) & 0xf;
    model->fpga.eval();
}

void s6_step(PaletteReplay* model, uint32_t count)
{
    for (uint32_t i = 0; i < count; ++i) {
        model->fpga.clk = 0;
        model->fpga.eval();
        model->fpga.clk = 1;
        model->fpga.eval();
    }
    model->cycles += count;
}

uint64_t s6_cycles(PaletteReplay* model) { return model->cycles; }
uint32_t s6_outputs(PaletteReplay* model) { return model->fpga.rgb; }
}
