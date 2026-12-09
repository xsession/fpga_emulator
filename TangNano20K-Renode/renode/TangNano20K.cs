using System;
using System.Runtime.InteropServices;
using System.Text;
using Antmicro.Migrant;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals;
using Antmicro.Renode.Peripherals.Timers;
using Antmicro.Renode.Peripherals.UART;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public sealed class TangNano20K : IUART, INumberedGPIOOutput, IGPIOReceiver, IDisposable
    {
        public TangNano20K(IMachine machine)
        {
            var outputs = new System.Collections.Generic.Dictionary<int, IGPIO>();
            for(var pin = 1; pin <= 88; ++pin) outputs.Add(pin, new GPIO());
            Connections = outputs;
            timer = new LimitTimer(machine.ClockSource, 1000000, this, "fpga-clock",
                limit: 10, direction: Direction.Ascending, enabled: false,
                eventEnabled: true, workMode: WorkMode.Periodic);
            timer.LimitReached += Tick;
        }

        public System.Collections.Generic.IReadOnlyDictionary<int, IGPIO> Connections { get; }
        public uint BaudRate => 115200;
        public Bits StopBits => Bits.One;
        public Parity ParityBit => Parity.None;

        [field: Transient]
        public event Action<byte> CharReceived;

        public void LoadModel(string library, string waveform = "")
        {
            lock(gate)
            {
                if(model != null) throw new RecoverableException("Unload the existing model first.");
                try
                {
                    model = new NativeModel(library, waveform);
                }
                catch(Exception e)
                {
                    throw new RecoverableException("Could not load FPGA model: " + e.Message);
                }
                foreach(var requested in requestedPins)
                    model.Drive(model.Handle, requested.Key, requested.Value);
                serialLog.Clear();
                timer.Reset();
                timer.Enabled = true;
            }
        }

        public void UnloadModel()
        {
            lock(gate)
            {
                timer.Enabled = false;
                model?.Dispose();
                model = null;
                foreach(var gpio in Connections.Values) gpio.Unset();
            }
        }

        public void Dispose()
        {
            lock(gate)
            {
                timer.LimitReached -= Tick;
                model?.Dispose();
                model = null;
            }
        }

        public void Reset()
        {
            lock(gate)
            {
                serialLog.Clear();
                model?.Reset(model.Handle);
                timer.Reset();
                timer.Enabled = model != null;
            }
        }

        public void OnGPIO(int number, bool value) => DrivePin(number, value ? 1 : 0);

        public void DrivePin(int pin, int value)
        {
            CheckPin(pin);
            if(value < -1 || value > 1) throw new RecoverableException("Pin level must be -1, 0, or 1.");
            lock(gate)
            {
                if(value == -1) requestedPins.Remove(pin);
                else requestedPins[pin] = value;
                model?.Drive(model.Handle, pin, value);
            }
        }

        public void SetButton(int number, bool pressed)
        {
            if(number < 1 || number > 2) throw new RecoverableException("Button number must be 1 or 2.");
            lock(gate)
            {
                var m = RequireModel();
                m.Button(m.Handle, number - 1, pressed ? 1 : 0);
            }
        }

        public void SetAuxClock(int pin, uint frequencyHz)
        {
            var index = Array.IndexOf(new[] {10, 11, 13}, pin);
            if(index < 0 || frequencyHz > 27000000)
                throw new RecoverableException("Choose pin 10, 11, or 13 and 0–27000000 Hz.");
            lock(gate)
            {
                var m = RequireModel();
                m.Clock(m.Handle, index, frequencyHz);
            }
        }

        public int ReadPin(int pin)
        {
            CheckPin(pin);
            lock(gate) { var m = RequireModel(); return m.Pin(m.Handle, pin); }
        }

        public ulong GetCycles() { lock(gate) { var m = RequireModel(); return m.Cycles(m.Handle); } }
        public int GetLeds() { lock(gate) { var m = RequireModel(); return m.Leds(m.Handle); } }
        public int GetRgb() { lock(gate) { var m = RequireModel(); return m.Rgb(m.Handle); } }
        public int PinContention() { lock(gate) { var m = RequireModel(); return m.Collision(m.Handle); } }
        public uint GetUartErrors() { lock(gate) { var m = RequireModel(); return m.UartErrors(m.Handle); } }

        public void ConfigureLcd(int width, int height, bool vsyncHigh)
        {
            if(width < 1 || height < 1 || width > 2048 || height > 2048)
                throw new RecoverableException("LCD width and height must each be between 1 and 2048.");
            lock(gate)
            {
                var m = RequireModel();
                m.ConfigureLcd(m.Handle, width, height, vsyncHigh ? 1 : 0);
            }
        }

        public void SaveLcd(string path)
        {
            lock(gate)
            {
                var m = RequireModel();
                if(m.SaveLcd(m.Handle, path) == 0)
                    throw new RecoverableException("No complete LCD frame or destination is unwritable.");
            }
        }

        public void ConfigureAudio(uint sampleRate)
        {
            if(sampleRate < 8000 || sampleRate > 192000)
                throw new RecoverableException("Audio sample rate must be between 8000 and 192000 Hz.");
            lock(gate)
            {
                var m = RequireModel();
                m.ConfigureAudio(m.Handle, sampleRate);
            }
        }

        public void SaveAudio(string path)
        {
            lock(gate)
            {
                var m = RequireModel();
                if(m.SaveAudio(m.Handle, path) == 0)
                    throw new RecoverableException("No complete I2S frames or destination is unwritable.");
            }
        }

        public void LoadFlash(string path)
        {
            lock(gate)
            {
                var m = RequireModel();
                if(m.LoadFlash(m.Handle, path) == 0)
                    throw new RecoverableException("Cannot load flash image. Supply a readable image up to 8 MiB.");
            }
        }

        public void SaveFlash(string path)
        {
            lock(gate)
            {
                var m = RequireModel();
                if(m.SaveFlash(m.Handle, path) == 0)
                    throw new RecoverableException("Cannot write flash image.");
            }
        }

        public void MountSd(string path)
        {
            lock(gate)
            {
                var m = RequireModel();
                if(m.MountSd(m.Handle, path) == 0)
                    throw new RecoverableException("Supply a readable raw SD image with a nonzero multiple of 512 bytes.");
            }
        }

        public void EjectSd() { lock(gate) { var m = RequireModel(); m.EjectSd(m.Handle); } }

        public void WriteChar(byte value)
        {
            lock(gate)
            {
                var m = RequireModel();
                if(m.UartWrite(m.Handle, value) == 0)
                    throw new RecoverableException("FPGA UART input queue is full.");
            }
        }

        public void SendUart(string value)
        {
            foreach(var octet in Encoding.UTF8.GetBytes(value)) WriteChar(octet);
        }

        public string ReadUartHex()
        {
            lock(gate)
            {
                var result = serialLog.ToString();
                serialLog.Clear();
                return result;
            }
        }

        public void SnapshotPins(string label, string pinNumbers)
        {
            var levels = new StringBuilder();
            lock(gate)
            {
                var m = RequireModel();
                foreach(var part in pinNumbers.Split(','))
                {
                    if(!int.TryParse(part, out var pin))
                        throw new RecoverableException("Use comma-separated package pin numbers.");
                    CheckPin(pin);
                    levels.Append(m.Pin(m.Handle, pin));
                }
            }
            this.Log(LogLevel.Info, "tang-pins {0} {1}", label, levels.ToString());
        }

        public void Report(string label)
        {
            this.Log(LogLevel.Info,
                "tang-test {0} cycles={1} leds={2} pin48={3} errors={4} conflict={5} uart={6}",
                label, GetCycles(), GetLeds(), ReadPin(48), GetUartErrors(), PinContention(), ReadUartHex());
        }

        private void Tick()
        {
            lock(gate)
            {
                if(model == null) return;
                model.Step(model.Handle, 270);
                foreach(var output in Connections)
                {
                    var value = model.Pin(model.Handle, output.Key) != 0;
                    if(output.Value.IsSet != value) output.Value.Set(value);
                }
                int octet;
                while((octet = model.UartRead(model.Handle)) >= 0)
                {
                    if(serialLog.Length >= 8192) serialLog.Remove(0, 2);
                    serialLog.Append(octet.ToString("X2"));
                    CharReceived?.Invoke((byte)octet);
                }
            }
        }

        private static void CheckPin(int pin)
        {
            if(pin < 1 || pin > 88) throw new RecoverableException("Use a QN88 package pin number from 1 to 88.");
        }

        private NativeModel RequireModel() =>
            model ?? throw new RecoverableException("Load a Verilated FPGA model first.");

        private readonly object gate = new object();
        private readonly LimitTimer timer;
        private readonly System.Collections.Generic.Dictionary<int, int> requestedPins =
            new System.Collections.Generic.Dictionary<int, int>();
        private readonly StringBuilder serialLog = new StringBuilder();
        [Transient]
        private NativeModel model;

        private sealed class NativeModel : IDisposable
        {
            public NativeModel(string library, string waveform)
            {
                module = NativeLibrary.Load(System.IO.Path.GetFullPath(library));
                try
                {
                    if(Bind<Version>("tang_abi")() != 1) throw new InvalidOperationException("Unsupported bridge ABI.");
                    destroy = Bind<Action>("tang_destroy");
                    Reset = Bind<Action>("tang_reset");
                    Step = Bind<StepFn>("tang_step");
                    Cycles = Bind<CycleFn>("tang_cycles");
                    Pin = Bind<IndexedRead>("tang_pin");
                    Collision = Bind<Read>("tang_collision");
                    Drive = Bind<IndexedWrite>("tang_drive");
                    Button = Bind<IndexedWrite>("tang_button");
                    Clock = Bind<ClockFn>("tang_clock");
                    Leds = Bind<Read>("tang_leds");
                    Rgb = Bind<Read>("tang_rgb");
                    ConfigureLcd = Bind<LcdFn>("tang_lcd");
                    SaveLcd = Bind<PathFn>("tang_lcd_save");
                    ConfigureAudio = Bind<StepFn>("tang_i2s");
                    SaveAudio = Bind<PathFn>("tang_i2s_save");
                    LoadFlash = Bind<PathFn>("tang_flash_load");
                    SaveFlash = Bind<PathFn>("tang_flash_save");
                    MountSd = Bind<PathFn>("tang_sd_mount");
                    EjectSd = Bind<Action>("tang_sd_eject");
                    UartErrors = Bind<Counter>("tang_uart_errors");
                    UartWrite = Bind<IndexedRead>("tang_uart_write");
                    UartRead = Bind<Read>("tang_uart_read");
                    Handle = Bind<Create>("tang_create")(waveform);
                    if(Handle == IntPtr.Zero) throw new InvalidOperationException("Unable to initialize the HDL or VCD file.");
                }
                catch
                {
                    NativeLibrary.Free(module);
                    throw;
                }
            }

            public void Dispose()
            {
                destroy(Handle);
                NativeLibrary.Free(module);
            }

            private T Bind<T>(string name) where T : Delegate =>
                Marshal.GetDelegateForFunctionPointer<T>(NativeLibrary.GetExport(module, name));

            [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate uint Version();
            [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
            private delegate IntPtr Create([MarshalAs(UnmanagedType.LPUTF8Str)] string wave);
            [UnmanagedFunctionPointer(CallingConvention.Cdecl)] public delegate void Action(IntPtr model);
            [UnmanagedFunctionPointer(CallingConvention.Cdecl)] public delegate void StepFn(IntPtr model, uint cycles);
            [UnmanagedFunctionPointer(CallingConvention.Cdecl)] public delegate ulong CycleFn(IntPtr model);
            [UnmanagedFunctionPointer(CallingConvention.Cdecl)] public delegate int IndexedRead(IntPtr model, int index);
            [UnmanagedFunctionPointer(CallingConvention.Cdecl)] public delegate int Read(IntPtr model);
            [UnmanagedFunctionPointer(CallingConvention.Cdecl)] public delegate uint Counter(IntPtr model);
            [UnmanagedFunctionPointer(CallingConvention.Cdecl)] public delegate void IndexedWrite(IntPtr model, int index, int value);
            [UnmanagedFunctionPointer(CallingConvention.Cdecl)] public delegate void ClockFn(IntPtr model, int index, uint rate);
            [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
            public delegate void LcdFn(IntPtr model, int width, int height, int vsyncHigh);
            [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
            public delegate int PathFn(IntPtr model, [MarshalAs(UnmanagedType.LPUTF8Str)] string path);

            public readonly IntPtr Handle;
            public readonly Action Reset, EjectSd;
            public readonly StepFn Step, ConfigureAudio;
            public readonly CycleFn Cycles;
            public readonly IndexedRead Pin, UartWrite;
            public readonly Read Collision, Leds, Rgb, UartRead;
            public readonly Counter UartErrors;
            public readonly IndexedWrite Drive, Button;
            public readonly ClockFn Clock;
            public readonly LcdFn ConfigureLcd;
            public readonly PathFn LoadFlash, SaveFlash, MountSd, SaveLcd, SaveAudio;
            private readonly IntPtr module;
            private readonly Action destroy;
        }
    }
}
