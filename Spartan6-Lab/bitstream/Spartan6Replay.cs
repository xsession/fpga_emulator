using System;
using System.Runtime.InteropServices;
using Antmicro.Migrant;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals;
using Antmicro.Renode.Peripherals.Timers;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public sealed class Spartan6Replay : IPeripheral, IDisposable
    {
        public Spartan6Replay(IMachine machine, uint cyclesPerTick = 320)
        {
            if(cyclesPerTick == 0)
                throw new ConstructionException("The FPGA requires at least one cycle per tick.");
            this.cyclesPerTick = cyclesPerTick;
            timer = new LimitTimer(machine.ClockSource, 1000000, this, "papilio-clock",
                limit: 10, direction: Direction.Ascending, enabled: false,
                eventEnabled: true, workMode: WorkMode.Periodic);
            timer.LimitReached += Tick;
        }

        public void LoadModel(string path)
        {
            lock(gate)
            {
                if(library != IntPtr.Zero)
                    throw new RecoverableException("Unload the existing model first.");
                try
                {
                    library = NativeLibrary.Load(path);
                    destroy = Export<Destroy>("s6_destroy");
                    setReset = Export<SetResetPin>("s6_reset");
                    step = Export<Step>("s6_step");
                    cycles = Export<Cycles>("s6_cycles");
                    outputs = NativeLibrary.TryGetExport(library, "s6_outputs", out var pins)
                        ? Marshal.GetDelegateForFunctionPointer<ReadOutputs>(pins) : Export<ReadOutputs>("s6_leds");
                    setInputs = NativeLibrary.TryGetExport(library, "s6_set_inputs", out var inputs)
                        ? Marshal.GetDelegateForFunctionPointer<SetInputs>(inputs) : null;
                    led0HighCycles = NativeLibrary.TryGetExport(library, "s6_led0_high_cycles", out var counter)
                        ? Marshal.GetDelegateForFunctionPointer<Cycles>(counter) : null;
                    instance = Export<Create>("s6_create")();
                    if(instance == IntPtr.Zero)
                        throw new InvalidOperationException("Could not initialize the decoded FPGA.");
                    timer.Reset();
                    timer.Enabled = true;
                }
                catch(Exception e)
                {
                    UnloadModel();
                    throw new RecoverableException("Could not load FPGA model: " + e.Message);
                }
            }
        }

        public void UnloadModel()
        {
            lock(gate)
            {
                timer.Enabled = false;
                ReleaseModel();
            }
        }

        public void Reset()
        {
            lock(gate)
            {
                if(instance != IntPtr.Zero)
                    setReset(instance, 1);
            }
        }

        public void SetReset(bool asserted)
        {
            lock(gate)
            {
                RequireModel();
                setReset(instance, asserted ? 1 : 0);
            }
        }

        public uint GetLeds()
        {
            lock(gate)
            {
                RequireModel();
                return outputs(instance);
            }
        }

        public void SetModelInputs(uint value)
        {
            lock(gate)
            {
                RequireModel();
                if(setInputs == null)
                    throw new RecoverableException("The loaded model has no general-purpose input port.");
                setInputs(instance, value);
            }
        }

        public void ReportOutputs(string label)
        {
            lock(gate)
            {
                RequireModel();
                this.Log(LogLevel.Info, "spartan-output {0} cycles={1} value={2}",
                    label, cycles(instance), outputs(instance));
            }
        }

        public void Report(string label)
        {
            lock(gate)
            {
                RequireModel();
                if(led0HighCycles == null)
                    this.Log(LogLevel.Info, "spartan-test {0} cycles={1} leds={2}",
                        label, cycles(instance), outputs(instance));
                else
                    this.Log(LogLevel.Info, "spartan-test {0} cycles={1} leds={2} led0_high={3}",
                        label, cycles(instance), outputs(instance), led0HighCycles(instance));
            }
        }

        public ulong GetLed0HighCycles()
        {
            lock(gate)
            {
                RequireModel();
                if(led0HighCycles == null)
                    throw new RecoverableException("The loaded model lacks the LED0 cycle counter.");
                return led0HighCycles(instance);
            }
        }

        public void Dispose()
        {
            lock(gate)
            {
                timer.LimitReached -= Tick;
                ReleaseModel();
            }
        }

        private void ReleaseModel()
        {
            if(instance != IntPtr.Zero)
            {
                destroy(instance);
                instance = IntPtr.Zero;
            }
            if(library != IntPtr.Zero)
            {
                NativeLibrary.Free(library);
                library = IntPtr.Zero;
            }
        }

        private T Export<T>(string name) where T : Delegate =>
            Marshal.GetDelegateForFunctionPointer<T>(NativeLibrary.GetExport(library, name));

        private void RequireModel()
        {
            if(instance == IntPtr.Zero)
                throw new RecoverableException("Load a decoded FPGA model first.");
        }

        private void Tick()
        {
            lock(gate)
            {
                if(instance != IntPtr.Zero)
                    step(instance, cyclesPerTick);
            }
        }

        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
        private delegate IntPtr Create();
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
        private delegate void Destroy(IntPtr model);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
        private delegate void SetResetPin(IntPtr model, int asserted);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
        private delegate void Step(IntPtr model, uint count);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
        private delegate ulong Cycles(IntPtr model);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
        private delegate uint ReadOutputs(IntPtr model);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
        private delegate void SetInputs(IntPtr model, uint value);

        private readonly object gate = new object();
        private readonly LimitTimer timer;
        private readonly uint cyclesPerTick;
        [Transient] private IntPtr instance, library;
        [Transient] private Destroy destroy;
        [Transient] private SetResetPin setReset;
        [Transient] private Step step;
        [Transient] private Cycles cycles;
        [Transient] private Cycles led0HighCycles;
        [Transient] private ReadOutputs outputs;
        [Transient] private SetInputs setInputs;
    }
}
