#include <cstdint>
#include <memory>
#include <string>
#include "Vfpga_top.h"

namespace {
constexpr uint64_t ns_per_second = 1000000000;
constexpr uint32_t max_hz = 500000000;
using Wide = unsigned __int128;

// Both clocks start low. Edge n occurs at n/(2*hz) seconds, including edges
// exactly on the deadline. The comparison below keeps this ratio exact.
uint64_t half_edges(uint64_t ns, uint32_t hz)
{
    return uint64_t(Wide(ns) * (2ULL * hz) / ns_per_second);
}

struct Model {
    VerilatedContext context;
    std::unique_ptr<Vfpga_top> dut;
    const uint32_t hz_a, hz_b;
    uint64_t edges_a = 0, edges_b = 0, now = 0;

    Model(uint32_t a, uint32_t b, const char* assets) : hz_a(a), hz_b(b)
    {
        context.threads(1);
        const std::string option = std::string("+fpga_asset_dir=") + assets;
        const char* args[] = {"fpga", option.c_str()};
        context.commandArgs(2, args);
        dut = std::make_unique<Vfpga_top>(&context);
        dut->clk_a = dut->clk_b = 0;
        dut->pins_in = 0;
        dut->eval();
    }

    void advance(uint64_t deadline)
    {
        const auto limit_a = half_edges(deadline, hz_a);
        const auto limit_b = half_edges(deadline, hz_b);
        while (edges_a < limit_a && edges_b < limit_b) {
            const auto time_a = Wide(edges_a + 1) * hz_b;
            const auto time_b = Wide(edges_b + 1) * hz_a;
            if (time_a <= time_b) dut->clk_a = (++edges_a & 1);
            if (time_b <= time_a) dut->clk_b = (++edges_b & 1);
            dut->eval();  // A coincidence is one HDL evaluation.
        }
        while (edges_a < limit_a) {
            dut->clk_a = (++edges_a & 1);
            dut->eval();
        }
        while (edges_b < limit_b) {
            dut->clk_b = (++edges_b & 1);
            dut->eval();
        }
        now = deadline;
    }

    ~Model() { dut->final(); }
};
}

extern "C" {
uint32_t fpga_abi() { return 1; }
void* fpga_create_at(uint32_t hz_a, uint32_t hz_b, const char* assets)
{
    if (!assets || !hz_a || hz_a > max_hz || hz_b > max_hz) return nullptr;
    try { return new Model(hz_a, hz_b, assets); } catch (...) { return nullptr; }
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
    const auto edges = clock_index ? m.edges_b : m.edges_a;
    return edges / 2 + edges % 2;
}
}
