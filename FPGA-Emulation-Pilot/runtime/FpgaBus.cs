using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using Antmicro.Migrant;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.Timers;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // An FPGA design behind a memory-mapped bridge (bus ABI 1, runtime/bus_model.cpp): each 8, 16 or
    // 32-bit access of a processor becomes one Avalon-MM transfer of the Verilated `fpga_bus_top`, at the
    // byte address inside the window. Before every transfer the fabric runs free up to the current virtual
    // time; a periodic tick (`pollHz`) does the same between accesses, so counters and interrupts in the
    // fabric follow virtual time. Connections[n] is FPGA-to-HPS interrupt n.
    //
    //   include @FpgaBus.cs
    //   fpga: Miscellaneous.FpgaBus @ sysbus <0xFF200000, +0x200000>
    //       [0-31] -> gic@[19-50]
    //   sysbus.fpga Load @fpga_bus.so 100000000
    public sealed class FpgaBus : IDoubleWordPeripheral, IWordPeripheral, IBytePeripheral, IKnownSize,
        INumberedGPIOOutput, IDisposable
    {
        public FpgaBus(IMachine machine, long size = 0x200000, ulong pollHz = 100000)
        {
            this.machine = machine;
            Size = size;
            var lines = new Dictionary<int, IGPIO>();
            for(var i = 0; i < 32; i++)
            {
                lines[i] = new GPIO();
            }
            Connections = lines;
            poll = new LimitTimer(machine.ClockSource, pollHz, this, "fabric", 1, Direction.Ascending, false, WorkMode.Periodic, true);
            poll.LimitReached += () => { lock(gate) { if(model != IntPtr.Zero) { Synchronize(); } } };
        }

        public void Load(string path, uint fabricHz)
        {
            Load(path, fabricHz, Path.GetDirectoryName(Path.GetFullPath(path)));
        }

        public void Load(string path, uint fabricHz, string assetDirectory)
        {
            lock(gate)
            {
                if(library != IntPtr.Zero) throw new RecoverableException("Unload the current FPGA model first.");
                try
                {
                    library = NativeLibrary.Load(path);
                    if(Export<Abi>("fpga_bus_abi")() != 1) throw new InvalidOperationException("Unsupported bus ABI.");
                    create = Export<Create>("fpga_bus_create");
                    destroy = Export<Destroy>("fpga_bus_destroy");
                    advance = Export<Advance>("fpga_bus_advance");
                    fabricNow = Export<Counter>("fpga_bus_now");
                    cyclesOf = Export<Counter>("fpga_bus_cycles");
                    write = Export<Write>("fpga_bus_write");
                    read = Export<Read>("fpga_bus_read");
                    irq = Export<Irq>("fpga_bus_irq");
                    hz = fabricHz;
                    assets = Path.GetFullPath(assetDirectory);
                    Start();
                }
                catch(Exception e)
                {
                    Unload();
                    throw new RecoverableException("Could not load FPGA model: " + e.Message);
                }
            }
        }

        public void Reset()
        {
            lock(gate)
            {
                if(library != IntPtr.Zero)
                {
                    Start();
                }
            }
        }

        public uint ReadDoubleWord(long offset) => Access(offset, 0xF, null) ?? 0;

        public void WriteDoubleWord(long offset, uint value) => Access(offset, 0xF, value);

        public ushort ReadWord(long offset) => (ushort)((Access(offset & ~3, (uint)(0x3 << (int)(offset & 2)), null) ?? 0) >> (int)(8 * (offset & 2)));

        public void WriteWord(long offset, ushort value) => Access(offset & ~3, (uint)(0x3 << (int)(offset & 2)), (uint)value << (int)(8 * (offset & 2)));

        public byte ReadByte(long offset) => (byte)((Access(offset & ~3, 1u << (int)(offset & 3), null) ?? 0) >> (int)(8 * (offset & 3)));

        public void WriteByte(long offset, byte value) => Access(offset & ~3, 1u << (int)(offset & 3), (uint)value << (int)(8 * (offset & 3)));

        public void Unload()
        {
            lock(gate)
            {
                poll.Enabled = false;
                if(model != IntPtr.Zero && destroy != null) destroy(model);
                model = IntPtr.Zero;
                if(library != IntPtr.Zero) NativeLibrary.Free(library);
                library = IntPtr.Zero;
                foreach(var line in Connections.Values) line.Unset();
            }
        }

        public void Dispose() { Unload(); }

        public long Size { get; }

        public IReadOnlyDictionary<int, IGPIO> Connections { get; }

        // fabric clock cycles run so far, and the fabric's own time in ns
        public ulong FabricCycles { get { lock(gate) { return model == IntPtr.Zero ? 0 : cyclesOf(model); } } }

        public ulong FabricNanoseconds { get { lock(gate) { return model == IntPtr.Zero ? 0 : fabricNow(model); } } }

        public ulong Transfers { get; private set; }

        // the FPGA-to-HPS interrupt lines as the fabric drives them now, bit n = Connections[n]
        public uint IrqLines { get { lock(gate) { if(model == IntPtr.Zero) return 0; Synchronize(); return irq(model); } } }

        // the machine's virtual time since Load, to compare with FabricNanoseconds
        public ulong VirtualNanoseconds => Now - epoch;

        private void Start()
        {
            if(model != IntPtr.Zero) destroy(model);
            model = create(hz, assets);
            if(model == IntPtr.Zero) throw new InvalidOperationException("The model refused the fabric clock.");
            epoch = Now;
            Transfers = 0;
            poll.Enabled = true;
            UpdateInterrupts();
        }

        private uint? Access(long offset, uint byteenable, uint? value)
        {
            lock(gate)
            {
                if(model == IntPtr.Zero)
                {
                    this.Log(LogLevel.Warning, "Access at 0x{0:X} with no FPGA model loaded", offset);
                    return null;
                }
                Synchronize();
                uint data = 0;
                var ok = value.HasValue
                    ? write(model, (uint)offset, value.Value, byteenable) != 0
                    : read(model, (uint)offset, byteenable, out data) != 0;
                Transfers++;
                if(!ok)
                {
                    this.Log(LogLevel.Warning, "{0} at 0x{1:X} timed out (waitrequest or no readdatavalid)", value.HasValue ? "Write" : "Read", offset);
                }
                UpdateInterrupts();
                return value.HasValue ? (uint?)null : data;
            }
        }

        private void Synchronize()
        {
            var elapsed = Now - epoch;
            advance(model, elapsed);
            UpdateInterrupts();
        }

        private void UpdateInterrupts()
        {
            var lines = model == IntPtr.Zero ? 0u : irq(model);
            for(var i = 0; i < 32; i++)
            {
                Connections[i].Set(((lines >> i) & 1) != 0);
            }
        }

        private ulong Now => machine.ElapsedVirtualTime.TimeElapsed.TotalNanoseconds;

        private T Export<T>(string name) where T : Delegate =>
            Marshal.GetDelegateForFunctionPointer<T>(NativeLibrary.GetExport(library, name));

        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate uint Abi();
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate IntPtr Create(uint hz, [MarshalAs(UnmanagedType.LPUTF8Str)] string assets);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate void Destroy(IntPtr instance);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate void Advance(IntPtr instance, ulong ns);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate ulong Counter(IntPtr instance);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate uint Write(IntPtr instance, uint address, uint data, uint byteenable);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate uint Read(IntPtr instance, uint address, uint byteenable, out uint data);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate uint Irq(IntPtr instance);

        private readonly object gate = new object();
        private readonly IMachine machine;
        private readonly LimitTimer poll;
        private uint hz;
        private string assets;
        private ulong epoch;
        [Transient] private IntPtr library, model;
        [Transient] private Create create;
        [Transient] private Destroy destroy;
        [Transient] private Advance advance;
        [Transient] private Counter fabricNow, cyclesOf;
        [Transient] private Write write;
        [Transient] private Read read;
        [Transient] private Irq irq;
    }
}
