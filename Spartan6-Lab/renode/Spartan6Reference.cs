using System;
using System.Globalization;

using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.Timers;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // Board-facing behavior for the reference design, not a model of the FPGA fabric.
    public sealed class Spartan6Reference : IDoubleWordPeripheral, IKnownSize
    {
        public Spartan6Reference(IMachine machine, uint initDelayUs = 300,
            uint doneDelayUs = 2200, uint responseDelayUs = 400)
        {
            if(initDelayUs == 0 || doneDelayUs <= initDelayUs || responseDelayUs == 0)
            {
                throw new ArgumentOutOfRangeException(nameof(doneDelayUs),
                    "Require 0 < initDelayUs < doneDelayUs and responseDelayUs > 0.");
            }

            this.machine = machine;
            this.doneDelayUs = doneDelayUs;
            this.initDelayUs = initDelayUs;
            this.responseDelayUs = responseDelayUs;
            IRQ = new GPIO();
            initTimer = new LimitTimer(machine.ClockSource, Frequency, this, "init",
                limit: initDelayUs, direction: Direction.Ascending, enabled: false,
                eventEnabled: true, workMode: WorkMode.OneShot);
            doneTimer = new LimitTimer(machine.ClockSource, Frequency, this, "done",
                limit: doneDelayUs, direction: Direction.Ascending, enabled: false,
                eventEnabled: true, workMode: WorkMode.OneShot);
            responseTimer = new LimitTimer(machine.ClockSource, Frequency, this, "response",
                limit: responseDelayUs, direction: Direction.Ascending, enabled: false,
                eventEnabled: true, workMode: WorkMode.OneShot);
            interruptionTimer = new LimitTimer(machine.ClockSource, Frequency, this, "interruption",
                limit: Math.Max(1u, responseDelayUs / 2), direction: Direction.Ascending, enabled: false,
                eventEnabled: true, workMode: WorkMode.OneShot);
            initTimer.LimitReached += FinishInitialization;
            doneTimer.LimitReached += FinishConfiguration;
            responseTimer.LimitReached += FinishCommand;
            interruptionTimer.LimitReached += InterruptCommand;
            Reset();
        }

        public long Size => 0x100;

        public GPIO IRQ { get; }

        public void SetStartupFault(int mode)
        {
            if(mode < (int)StartupFault.None || mode > (int)StartupFault.ResetDuringFirstCommand)
            {
                throw new ArgumentOutOfRangeException(nameof(mode), "Choose a mode from 0 to 6.");
            }
            if((mode == (int)StartupFault.ReadyBeforeDeadline && initDelayUs >= BeforeDeadlineUs) ||
                (mode == (int)StartupFault.ReadyAfterDeadline && initDelayUs >= AfterDeadlineUs) ||
                (mode == (int)StartupFault.ResetDuringFirstCommand && responseDelayUs < 2))
            {
                throw new ArgumentOutOfRangeException(nameof(mode), "The timer settings do not support this fault.");
            }
            startupFault = (StartupFault)mode;
        }

        public void Reset()
        {
            attempts = 0;
            ClearBoardState();
        }

        public uint ReadDoubleWord(long offset)
        {
            switch((Register)offset)
            {
                case Register.Control:
                    return 0;
                case Register.Status:
                    return (uint)status;
                case Register.Argument:
                    return argument;
                case Register.Result:
                    return result;
                case Register.IrqStatus:
                    return irqPending ? 1u : 0u;
                case Register.Id:
                    return ReferenceId;
                case Register.Attempts:
                    return attempts;
                default:
                    this.Log(LogLevel.Warning, "Unmapped FPGA read at +0x{0:X}", offset);
                    return 0;
            }
        }

        public void WriteDoubleWord(long offset, uint value)
        {
            switch((Register)offset)
            {
                case Register.Control:
                    if(value == Restart)
                    {
                        StartConfiguration();
                    }
                    else if(value == Submit)
                    {
                        StartCommand();
                    }
                    else if(value != 0)
                    {
                        this.Log(LogLevel.Warning, "Unsupported FPGA control write 0x{0:X8}", value);
                    }
                    break;
                case Register.Argument:
                    if((status & (Status.Done | Status.Busy)) == Status.Done)
                    {
                        argument = value;
                    }
                    else
                    {
                        this.Log(LogLevel.Warning, "FPGA argument write while unavailable");
                    }
                    break;
                case Register.IrqStatus:
                    if((value & 1u) != 0)
                    {
                        SetIrq(false);
                    }
                    break;
                default:
                    this.Log(LogLevel.Warning, "Ignored FPGA write at +0x{0:X}, value 0x{1:X8}", offset, value);
                    break;
            }
        }

        private void ClearBoardState()
        {
            initTimer.Reset();
            doneTimer.Reset();
            responseTimer.Reset();
            interruptionTimer.Reset();
            status = 0;
            argument = 0;
            pendingArgument = 0;
            result = 0;
            activeFault = StartupFault.None;
            SetIrq(false);
        }

        private void StartConfiguration()
        {
            ClearBoardState();
            attempts++;
            activeFault = startupFault;
            if(attempts > 1 && activeFault != StartupFault.AlwaysTimeout)
            {
                activeFault = StartupFault.None;
            }
            LogEvent("reset", $"attempt={attempts} mode={activeFault}");
            initTimer.Enabled = true;
            if(activeFault != StartupFault.FirstTimeout && activeFault != StartupFault.AlwaysTimeout)
            {
                doneTimer.Limit = activeFault == StartupFault.ReadyBeforeDeadline ? BeforeDeadlineUs :
                    activeFault == StartupFault.ReadyAfterDeadline ? AfterDeadlineUs : doneDelayUs;
                doneTimer.Enabled = true;
            }
        }

        private void FinishInitialization()
        {
            status |= Status.InitReleased;
            LogEvent("init_released", $"attempt={attempts}");
        }

        private void FinishConfiguration()
        {
            if(activeFault == StartupFault.FirstConfigError)
            {
                status = Status.ConfigurationError;
                LogEvent("configuration_error", $"attempt={attempts}");
                return;
            }

            status |= Status.Done;
            LogEvent("done", $"attempt={attempts}");
        }

        private void StartCommand()
        {
            if((status & (Status.Done | Status.Busy)) != Status.Done || irqPending)
            {
                this.Log(LogLevel.Warning, "FPGA command while unavailable or IRQ pending");
                return;
            }

            pendingArgument = argument;
            status |= Status.Busy;
            responseTimer.Reset();
            responseTimer.Enabled = true;
            if(activeFault == StartupFault.ResetDuringFirstCommand)
            {
                interruptionTimer.Enabled = true;
            }
            LogEvent("command", $"argument=0x{pendingArgument:X8}");
        }

        private void InterruptCommand()
        {
            ClearBoardState();
            LogEvent("external_reset", $"attempt={attempts}");
        }

        private void FinishCommand()
        {
            result = pendingArgument ^ ResponseMask;
            status &= ~Status.Busy;
            LogEvent("response", $"result=0x{result:X8}");
            SetIrq(true);
        }

        private void SetIrq(bool value)
        {
            if(irqPending != value)
            {
                LogEvent("irq", $"asserted={(value ? 1 : 0)}");
            }
            irqPending = value;
            IRQ.Set(value);
        }

        private void LogEvent(string name, string fields)
        {
            var elapsed = machine.ElapsedVirtualTime.TimeElapsed.TotalMicroseconds;
            this.Log(LogLevel.Info, "fpga.{0} t_us={1} {2}", name,
                elapsed.ToString("0.000", CultureInfo.InvariantCulture), fields);
        }

        private const long Frequency = 1000000;
        private const uint BeforeDeadlineUs = 7600;
        private const uint AfterDeadlineUs = 8400;
        private const uint ReferenceId = 0x53364C42;
        private const uint ResponseMask = 0xA5A55A5A;
        private const uint Restart = 1u;
        private const uint Submit = 2u;

        private readonly IMachine machine;
        private readonly uint initDelayUs;
        private readonly uint doneDelayUs;
        private readonly uint responseDelayUs;
        private readonly LimitTimer initTimer;
        private readonly LimitTimer doneTimer;
        private readonly LimitTimer responseTimer;
        private readonly LimitTimer interruptionTimer;
        private Status status;
        private StartupFault startupFault;
        private StartupFault activeFault;
        private uint attempts;
        private uint argument;
        private uint pendingArgument;
        private uint result;
        private bool irqPending;

        private enum Register : long
        {
            Control = 0x00,
            Status = 0x04,
            Argument = 0x08,
            Result = 0x0C,
            IrqStatus = 0x10,
            Id = 0x14,
            Attempts = 0x18,
        }

        [Flags]
        private enum Status : uint
        {
            InitReleased = 1u << 0,
            Done = 1u << 1,
            ConfigurationError = 1u << 2,
            Busy = 1u << 3,
        }

        private enum StartupFault
        {
            None = 0,
            FirstTimeout = 1,
            AlwaysTimeout = 2,
            FirstConfigError = 3,
            ReadyBeforeDeadline = 4,
            ReadyAfterDeadline = 5,
            ResetDuringFirstCommand = 6,
        }
    }
}
