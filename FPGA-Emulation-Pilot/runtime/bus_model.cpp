// Native wrapper for FPGA designs that a processor reaches over a memory-mapped bridge (bus ABI 1),
// such as the Arria 10 or Cyclone V HPS-to-FPGA bridges. The Verilated top module is `fpga_bus_top`:
//
//   input         clk, reset            // one fabric clock; reset is held for the first 4 cycles
//   input  [N:0]  address               // byte address inside the bridge window
//   input         read, write
//   input  [31:0] writedata
//   input  [3:0]  byteenable
//   output [31:0] readdata
//   output        waitrequest, readdatavalid
//   output [31:0] irq                   // FPGA-to-HPS interrupt lines, level sensitive
//
// The bus follows Avalon-MM: a command is accepted at the rising edge where waitrequest is low; read data
// is taken at the first rising edge with readdatavalid high (in the accepting cycle for latency 0).
// Time is counted in fabric clock cycles; fpga_bus_advance() lets the fabric run free up to a deadline,
// and each transfer moves the fabric on by the cycles it takes.
#include <cstdint>
#include <memory>
#include <string>
#include "Vfpga_bus_top.h"

namespace {
constexpr uint64_t ns_per_second = 1000000000;
constexpr unsigned max_wait = 100000;
using Wide = unsigned __int128;

struct Model {
    VerilatedContext context;
    std::unique_ptr<Vfpga_bus_top> dut;
    uint32_t hz;
    uint64_t cycles = 0;

    Model(uint32_t hz, const char* assets) : hz(hz)
    {
        context.threads(1);
        const std::string option = std::string("+fpga_asset_dir=") + assets;
        const char* args[] = {"fpga", option.c_str()};
        context.commandArgs(2, args);
        dut = std::make_unique<Vfpga_bus_top>(&context);
        dut->clk = 0;
        dut->read = 0;
        dut->write = 0;
        dut->reset = 1;
        dut->eval();
        for (int i = 0; i < 4; ++i) cycle();
        dut->reset = 0;
        dut->eval();
    }

    // one full clock period: rising edge at (cycles + 1/2) / hz, falling edge at (cycles + 1) / hz
    void cycle()
    {
        dut->clk = 1;
        dut->eval();
        dut->clk = 0;
        dut->eval();
        ++cycles;
    }

    uint64_t now_ns() const { return uint64_t(Wide(cycles) * ns_per_second / hz); }

    void advance(uint64_t deadline_ns)
    {
        // cycles whose rising edge is at or before the deadline
        const uint64_t target = uint64_t((Wide(deadline_ns) * hz * 2 + ns_per_second) / (2 * ns_per_second));
        while (cycles < target) cycle();
    }

    bool transfer(bool is_write, uint32_t address, uint32_t data, uint32_t byteenable, uint32_t* result)
    {
        dut->address = address;
        dut->writedata = data;
        dut->byteenable = byteenable;
        dut->write = is_write;
        dut->read = !is_write;
        dut->eval();
        unsigned waited = 0;
        while (dut->waitrequest) {
            if (++waited > max_wait) { dut->read = dut->write = 0; dut->eval(); return false; }
            cycle();
        }
        const bool immediate = !is_write && dut->readdatavalid;
        if (immediate) *result = dut->readdata;
        cycle();                              // the accepting edge
        dut->read = dut->write = 0;
        dut->eval();
        if (is_write || immediate) return true;
        for (waited = 0; !dut->readdatavalid; cycle())
            if (++waited > max_wait) return false;
        *result = dut->readdata;
        cycle();
        return true;
    }

    ~Model() { dut->final(); }
};
}

extern "C" {
uint32_t fpga_bus_abi() { return 1; }

void* fpga_bus_create(uint32_t hz, const char* assets)
{
    if (!hz || !assets) return nullptr;
    try { return new Model(hz, assets); } catch (...) { return nullptr; }
}

void fpga_bus_destroy(void* model) { delete static_cast<Model*>(model); }

void fpga_bus_advance(void* model, uint64_t deadline_ns) { static_cast<Model*>(model)->advance(deadline_ns); }

uint64_t fpga_bus_now(void* model) { return static_cast<Model*>(model)->now_ns(); }

uint64_t fpga_bus_cycles(void* model) { return static_cast<Model*>(model)->cycles; }

// 1 when the write was accepted, 0 after max_wait cycles of waitrequest
uint32_t fpga_bus_write(void* model, uint32_t address, uint32_t data, uint32_t byteenable)
{
    uint32_t unused = 0;
    return static_cast<Model*>(model)->transfer(true, address, data, byteenable, &unused) ? 1 : 0;
}

// 1 and *data when the read completed, 0 on a timeout
uint32_t fpga_bus_read(void* model, uint32_t address, uint32_t byteenable, uint32_t* data)
{
    return static_cast<Model*>(model)->transfer(false, address, 0, byteenable, data) ? 1 : 0;
}

uint32_t fpga_bus_irq(void* model) { return static_cast<Model*>(model)->dut->irq; }
}
