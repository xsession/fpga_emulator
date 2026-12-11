using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using Antmicro.Migrant;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public sealed class FpgaPins : IPeripheral, IDisposable
    {
        public FpgaPins(IMachine machine) { this.machine = machine; }

        public void Load(string path, uint clockA, uint clockB)
        {
            Load(path, clockA, clockB, Path.GetDirectoryName(Path.GetFullPath(path)));
        }

        public void Load(string path, uint clockA, uint clockB, string assetDirectory)
        {
            clockSpec = null;
            Open(path, clockA, clockB, assetDirectory);
        }

        // Any number of clocks: "hz@phase/high" per clock, comma separated, phase and high time in
        // millidegrees of the clock's own period (0 to 359999; 180000 is a 50 % duty cycle), in the
        // order of the clock ports the model was built with. Needs a model of ABI 2.
        public void LoadClocks(string path, string clocks, string assetDirectory)
        {
            var parts = clocks.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries);
            var hz = new uint[parts.Length];
            var phase = new uint[parts.Length];
            var high = new uint[parts.Length];
            for(var i = 0; i < parts.Length; i++)
            {
                var at = parts[i].Split('@');
                var rest = at.Length == 2 ? at[1].Split('/') : new string[0];
                if(rest.Length != 2 || !uint.TryParse(at[0], out hz[i]) || !uint.TryParse(rest[0], out phase[i])
                   || !uint.TryParse(rest[1], out high[i]))
                    throw new RecoverableException($"Clock {i}: expected hz@phase/high, got '{parts[i]}'.");
            }
            clockSpec = new[] { hz, phase, high };
            Open(path, parts.Length > 0 ? hz[0] : 0, parts.Length > 1 ? hz[1] : 0, assetDirectory);
        }

        private void Open(string path, uint clockA, uint clockB, string assetDirectory)
        {
            lock(gate)
            {
                if(library != IntPtr.Zero) throw new RecoverableException("Unload the current FPGA model first.");
                try
                {
                    library = NativeLibrary.Load(path);
                    var abi = Export<Abi>("fpga_abi")();
                    if(abi != 1 && abi != 2) throw new InvalidOperationException("Unsupported pin ABI.");
                    if(clockSpec != null)
                    {
                        if(abi != 2) throw new InvalidOperationException("The model has only two clocks (ABI 1).");
                        createClocks = Export<CreateClocks>("fpga_create_clocks");
                        clockCount = Export<Abi>("fpga_clock_count")();
                        if(clockCount != clockSpec[0].Length)
                            throw new InvalidOperationException($"The model has {clockCount} clocks, {clockSpec[0].Length} were given.");
                    }
                    else
                    {
                        clockCount = abi == 2 ? Export<Abi>("fpga_clock_count")() : 2;
                    }
                    create = Export<Create>("fpga_create");
                    createAt = NativeLibrary.TryGetExport(library, "fpga_create_at", out var symbol)
                        ? Marshal.GetDelegateForFunctionPointer<CreateAt>(symbol) : null;
                    assets = Path.GetFullPath(assetDirectory);
                    destroy = Export<Destroy>("fpga_destroy");
                    advance = Export<Advance>("fpga_advance");
                    drive = Export<DrivePins>("fpga_drive");
                    read = Export<ReadPins>("fpga_outputs");
                    edges = Export<EdgeCount>("fpga_rising_edges");
                    hzA = clockA;
                    hzB = clockB;
                    Reset();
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
                if(library == IntPtr.Zero) return;
                var fresh = clockSpec != null ? createClocks((uint)clockSpec[0].Length, clockSpec[0], clockSpec[1], clockSpec[2], assets)
                    : createAt == null ? create(hzA, hzB) : createAt(hzA, hzB, assets);
                if(fresh == IntPtr.Zero) throw new RecoverableException("Could not create an FPGA instance for these clocks.");
                CloseTrace();
                if(model != IntPtr.Zero) destroy(model);
                model = fresh;
                epoch = Now;
            }
        }

        public void Drive(uint value)
        {
            lock(gate)
            {
                Synchronize();
                drive(model, value);
            }
        }

        public void Sample(string label)
        {
            lock(gate)
            {
                var ns = Synchronize();
                var pins = read(model);
                var counts = new string[clockCount];
                for(var i = 0u; i < clockCount; i++) counts[i] = edges(model, i).ToString();
                this.Log(LogLevel.Info, "fpga-sample {0} ns={1} a={2} b={3} value={4} oe={5} edges={6}",
                    label, ns, edges(model, 0), edges(model, 1), (uint)pins, pins >> 32, string.Join(",", counts));
            }
        }

        // The script uses an integer duration in the same Renode time domain.
        public void RunForNanoseconds(ulong ns)
        {
            EmulationManager.Instance.CurrentEmulation.RunFor(TimeInterval.FromNanoseconds(ns));
        }

        // Capture at periodic deadlines during ordinary virtual-time synchronization.
        // A monitor drive on the same nanosecond follows the trace sample.
        public void BeginTrace(string path, ulong periodNs, ulong count)
        {
            lock(gate)
            {
                if(writer != null) throw new RecoverableException("Finish the current FPGA trace first.");
                var now = Synchronize();
                if(periodNs == 0 || count == 0 || count > (ulong.MaxValue - now) / periodNs)
                    throw new RecoverableException("Trace interval or count is outside the virtual time range.");
                writer = new BinaryWriter(new BufferedStream(File.Open(path, FileMode.CreateNew, FileAccess.Write), 65536));
                try
                {
                    nextSample = now + periodNs;
                    tracePeriod = periodNs;
                    remaining = count;
                    writer.Write(Encoding.ASCII.GetBytes("FPGAPIN1"));
                    writer.Write(nextSample);
                    writer.Write(periodNs);
                    writer.Write(count);
                }
                catch { CloseTrace(); throw; }
            }
        }

        public void FinishTrace()
        {
            lock(gate)
            {
                if(writer == null) throw new RecoverableException("No active FPGA trace.");
                Synchronize();
                if(remaining != 0) throw new RecoverableException("The final sample time has not elapsed.");
                CloseTrace();
            }
        }

        private void CloseTrace()
        {
            if(writer != null) { writer.Dispose(); writer = null; }
            remaining = 0;
        }

        public void Unload()
        {
            lock(gate)
            {
                CloseTrace();
                if(model != IntPtr.Zero) { destroy(model); model = IntPtr.Zero; }
                if(library != IntPtr.Zero) { NativeLibrary.Free(library); library = IntPtr.Zero; }
            }
        }
        public void Dispose() { Unload(); }

        private ulong Synchronize()
        {
            if(model == IntPtr.Zero) throw new RecoverableException("Load an FPGA model first.");
            var now = Now;
            if(now < epoch) throw new RecoverableException("Virtual time moved backwards.");
            var elapsed = now - epoch;
            while(remaining > 0 && nextSample <= elapsed)
            {
                if(advance(model, nextSample) == 0) throw new RecoverableException("Trace time moved backwards.");
                writer.Write(read(model));
                if(--remaining != 0) nextSample += tracePeriod;
            }
            if(advance(model, elapsed) == 0) throw new RecoverableException("Virtual time moved backwards.");
            return elapsed;
        }

        private ulong Now => machine.ElapsedVirtualTime.TimeElapsed.TotalNanoseconds;
        private T Export<T>(string name) where T : Delegate =>
            Marshal.GetDelegateForFunctionPointer<T>(NativeLibrary.GetExport(library, name));
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate uint Abi();
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate IntPtr Create(uint a, uint b);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate IntPtr CreateAt(uint a, uint b, [MarshalAs(UnmanagedType.LPUTF8Str)] string root);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate IntPtr CreateClocks(uint count, uint[] hz, uint[] phase, uint[] high, [MarshalAs(UnmanagedType.LPUTF8Str)] string root);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate void Destroy(IntPtr instance);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate uint Advance(IntPtr instance, ulong ns);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate void DrivePins(IntPtr instance, uint value);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate ulong ReadPins(IntPtr instance);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate ulong EdgeCount(IntPtr instance, uint clock);
        private readonly object gate = new object();
        private readonly IMachine machine;
        private uint hzA, hzB, clockCount;
        private uint[][] clockSpec;
        [Transient] private CreateClocks createClocks;
        private string assets;
        private ulong epoch;
        [Transient] private BinaryWriter writer;
        private ulong tracePeriod, nextSample, remaining;
        [Transient] private IntPtr library, model;
        [Transient] private Create create;
        [Transient] private CreateAt createAt;
        [Transient] private Destroy destroy;
        [Transient] private Advance advance;
        [Transient] private DrivePins drive;
        [Transient] private ReadPins read;
        [Transient] private EdgeCount edges;
    }
}
