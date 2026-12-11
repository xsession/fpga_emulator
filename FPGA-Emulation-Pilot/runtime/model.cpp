#include <cstdint>
#include <memory>
#include <string>
#include <vector>
#include "Vfpga_top.h"
// Written by run.py for each case: FPGA_CLOCKS and fpga_set_clock(), which names the clock ports.
#include "fpga_clocks.h"

namespace {
constexpr uint64_t ns_per_second = 1000000000;
constexpr uint32_t max_hz = 500000000;
// A period is 360000 units (millidegrees), so phases and duty cycles in millidegrees are exact.
constexpr int64_t turn = 360000;
using Wide = __int128;

int64_t floor_half(int64_t j) { return j >= 0 ? j / 2 : -((1 - j) / 2); }

// One clock: frequency, start delay (phase) and high time, both in millidegrees of its period.
// With phase 0 and a high time of 180000 it is the clock of ABI 1: low for the first half
// period, rising edge n at (n + 1/2)/hz seconds, falling at (n + 1)/hz.
struct Clock {
    uint32_t hz = 0;
    int64_t shift = 0, high = turn / 2;
    int64_t next = 0;          // index of the next edge: even rising, odd falling
    uint64_t rising = 0;
    uint8_t level = 0;

    // time of edge j in units of 1/(turn*hz) seconds
    int64_t at(int64_t j) const
    {
        const int64_t m = floor_half(j);
        return (j & 1) ? shift + (m + 1) * turn : shift + (turn - high) + m * turn;
    }

    void start()
    {
        next = -2;
        while (at(next) <= 0) ++next;   // edges at or before time 0 set the level the clock starts with
        level = (next & 1) ? 1 : 0;
        rising = 0;
    }

    // edge time scaled for comparison with another clock: at/(turn*hz) < at'/(turn*hz') <=> at*hz' < at'*hz
    bool due(uint64_t deadline_ns) const
    {
        return hz && Wide(at(next)) * ns_per_second <= Wide(deadline_ns) * turn * hz;
    }
};

struct Model {
    VerilatedContext context;
    std::unique_ptr<Vfpga_top> dut;
    std::vector<Clock> clocks;
    uint64_t now = 0;

    Model(const std::vector<Clock>& setup, const char* assets) : clocks(setup)
    {
        context.threads(1);
        const std::string option = std::string("+fpga_asset_dir=") + assets;
        const char* args[] = {"fpga", option.c_str()};
        context.commandArgs(2, args);
        dut = std::make_unique<Vfpga_top>(&context);
        for (unsigned i = 0; i < clocks.size(); ++i) {
            clocks[i].start();
            fpga_set_clock(*dut, i, clocks[i].level);
        }
        dut->pins_in = 0;
        dut->eval();
    }

    void advance(uint64_t deadline)
    {
        for (;;) {
            int first = -1;
            for (unsigned i = 0; i < clocks.size(); ++i) {
                if (!clocks[i].due(deadline)) continue;
                if (first < 0 || Wide(clocks[i].at(clocks[i].next)) * clocks[first].hz
                                     < Wide(clocks[first].at(clocks[first].next)) * clocks[i].hz)
                    first = int(i);
            }
            if (first < 0) break;
            const Wide when = Wide(clocks[first].at(clocks[first].next));
            const uint32_t when_hz = clocks[first].hz;
            // all edges at the same instant change together: one HDL evaluation
            for (unsigned i = 0; i < clocks.size(); ++i) {
                auto& c = clocks[i];
                if (!c.due(deadline) || Wide(c.at(c.next)) * when_hz != when * c.hz) continue;
                c.level = (c.next & 1) ? 0 : 1;
                if (c.level) ++c.rising;
                ++c.next;
                fpga_set_clock(*dut, i, c.level);
            }
            dut->eval();
        }
        now = deadline;
    }

    ~Model() { dut->final(); }
};

Model* make(const std::vector<Clock>& clocks, const char* assets)
{
    if (!assets || clocks.empty() || !clocks[0].hz) return nullptr;
    for (const auto& c : clocks)
        if (c.hz > max_hz || c.shift < 0 || c.shift >= turn || c.high <= 0 || c.high >= turn) return nullptr;
    try { return new Model(clocks, assets); } catch (...) { return nullptr; }
}
}

extern "C" {
// ABI 2: any number of clocks with phase and duty cycle; the ABI 1 calls remain.
uint32_t fpga_abi() { return 2; }
uint32_t fpga_clock_count() { return FPGA_CLOCKS; }
void* fpga_create_clocks(uint32_t count, const uint32_t* hz, const uint32_t* phase_millideg,
                         const uint32_t* high_millideg, const char* assets)
{
    if (count != FPGA_CLOCKS || !hz || !phase_millideg || !high_millideg) return nullptr;
    std::vector<Clock> clocks(count);
    for (uint32_t i = 0; i < count; ++i) {
        clocks[i].hz = hz[i];
        clocks[i].shift = phase_millideg[i];
        clocks[i].high = high_millideg[i];
    }
    return make(clocks, assets);
}
void* fpga_create_at(uint32_t hz_a, uint32_t hz_b, const char* assets)
{
    std::vector<Clock> clocks(FPGA_CLOCKS);
    if (FPGA_CLOCKS > 0) clocks[0].hz = hz_a;
    if (FPGA_CLOCKS > 1) clocks[1].hz = hz_b;
    return make(clocks, assets);
}
void* fpga_create(uint32_t hz_a, uint32_t hz_b) { return fpga_create_at(hz_a, hz_b, "."); }
void fpga_destroy(void* model) { delete static_cast<Model*>(model); }
uint32_t fpga_advance(void* model, uint64_t ns)
{
    auto& m = *static_cast<Model*>(model);
    if (ns < m.now) return 0;
    m.advance(ns);
    return 1;
}
void fpga_drive(void* model, uint32_t pins)
{
    auto& dut = *static_cast<Model*>(model)->dut;
    dut.pins_in = pins;
    dut.eval();
}
uint64_t fpga_outputs(void* model)
{
    const auto& dut = *static_cast<Model*>(model)->dut;
    return (uint64_t(dut.pins_oe) << 32) | dut.pins_out;
}
uint64_t fpga_rising_edges(void* model, uint32_t clock_index)
{
    const auto& m = *static_cast<Model*>(model);
    return clock_index < m.clocks.size() ? m.clocks[clock_index].rising : 0;
}
}
