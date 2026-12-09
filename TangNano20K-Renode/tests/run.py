#!/usr/bin/env python3
"""Exercise the native devices and the replacement FPGA design through Renode."""

import argparse
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import tang


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cc", default=os.environ.get("CXX", "g++"))
    parser.add_argument("--renode", default=os.environ.get("RENODE", "renode"))
    parser.add_argument("--verilator", default=os.environ.get("VERILATOR", "verilator"))
    args = parser.parse_args()
    tang.BUILD.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="device-regression-", dir=tang.BUILD) as scratch:
        path = Path(scratch)
        native = path / "peripherals"
        subprocess.run(
            [args.cc, "-std=c++20", "-Wall", "-Wextra", "-Werror", "-I", ROOT / "native",
             ROOT / "tests/peripherals.cpp", "-o", native],
            check=True,
        )
        subprocess.run([native, path], check=True)
        print("PASS SPI NOR identification, page wrap, write protection, sector erase, SDHC reads, RGB565 decoding")

        fixture_model = path / "libfixture.so"
        tang.build(args.verilator, [ROOT / "rtl/sdram32.sv", ROOT / "tests/peripheral_fixture.sv"], fixture_model)
        frame = path / "lcd.ppm"
        audio = path / "i2s.wav"
        sd_image = path / "inserted-card.img"
        sd_image.write_bytes(bytes(512))
        report = tang.run(
            args.renode, fixture_model, 60,
            [
                "sysbus.fpga ConfigureLcd 2 2 true",
                "sysbus.fpga ConfigureAudio 48000",
                f"sysbus.fpga MountSd {tang.renode_string(sd_image)}",
                'emulation RunFor "0.001"',
                'sysbus.fpga Report "fixture"',
                "sysbus.fpga GetRgb",
                f"sysbus.fpga SaveLcd {tang.renode_string(frame)}",
                f"sysbus.fpga SaveAudio {tang.renode_string(audio)}",
                "sysbus.fpga UnloadModel",
            ],
        )
        log = (report / "renode.log").read_text(encoding="utf-8", errors="replace")
        panel_data = bytes.fromhex("ff0000 00ff00 ff0000 00ff00")
        assert frame.read_bytes() == b"P6\n2 2\n255\n" + panel_data, log
        assert "tang-test fixture cycles=27000 leds=3" in log, log
        assert re.search(r"^0x0*123456$", log, re.MULTILINE | re.IGNORECASE), log
        assert "There was an error" not in log and "[ERROR]" not in log, log
        with wave.open(str(audio)) as capture:
            assert (capture.getnchannels(), capture.getsampwidth(), capture.getframerate()) == (2, 2, 48000)
            assert capture.readframes(1) == bytes.fromhex("5614 ab89")
        print("PASS replacement HDL, SD SPI pins, SDRAM masked readback, WS2812 latch, LCD capture, I2S WAV capture")


if __name__ == "__main__":
    main()
