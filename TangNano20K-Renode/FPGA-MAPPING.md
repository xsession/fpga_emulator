# Tang Nano 20K FPGA mapping and Renode replay

Target board profile is the Sipeed Tang Nano 20K with GW2AR-LV18QN88C8/I7. The open flow uses the `GW2A-18C` device database and expects a Gowin GW2A(R)-18 family JTAG IDCODE of `0x0000081b` with an 8-bit instruction register. The shared IDCODE identifies a family. Verify the package, board revision, and BSDL separately.

JTAG discovers the TAP and samples the pad boundary register. The fabric map comes from the Apicula device data and controlled experiments with supported Gowin `.fs` files. Internal LUTs and routing switches are outside the IEEE 1149.1 boundary register. The same workflow can connect a decoded design to that board's Renode pad model.

## 1. Discover the board

Use the onboard USB programmer with openFPGALoader on the computer connected to the FPGA. Run the scanner with the tool in PATH.

```sh
python3 map_fpga.py scan
```

This runs board detection and stores the raw transcript and parsed chain under `build/mapping/jtag`. A successful result contains the device index, IDCODE, and tool-reported model and IR length when available. `--frequency` is in Hz.

### Sample physical pads

Supply the vendor's exact package BSDL and an adapter-only OpenOCD configuration for a JTAG adapter connected to the FPGA TAP. Sipeed marks the four JTAG test points and ground on the board. The onboard BL616 can be used through openFPGALoader for discovery. The OpenOCD SAMPLE workflow was verified with OpenOCD's remote-bitbang driver and a virtual TAP, so check the adapter configuration for your physical cable.

```sh
python3 map_fpga.py bsdl /path/to/GW2AR_QN88.bsdl
python3 map_fpga.py sample /path/to/GW2AR_QN88.bsdl --adapter /path/to/adapter.cfg --count 16
```

The generated OpenOCD sequence checks the TAP IDCODE, selects the BSDL's SAMPLE instruction, reads the boundary register in fields of up to 32 bits, and returns the TAP to reset. It records individual scan-cell values, their signal names and cell functions, and physical pin labels where the BSDL provides them. The real openFPGALoader command is detection-only. The sample command uses the selected adapter configuration, so supply a file that configures the adapter and does not declare a TAP or perform target operations. Capture output remains explicit even when the vendor's BSDL leaves a cell or port unbonded.

An already-captured TDO word can be decoded with `bsdl --tdo HEX`. Supply the least-significant scan cell at bit zero and repeat `--tdo` for several samples. Check that the selected BSDL pin map resolves the pins you intend to correlate.

## 2. Export the fabric and map feature bits

Use Python 3.11 or later with the pinned mapping toolchain. The supported versions are installed in an isolated environment, leaving the tools you use for programming separate from the experiment.

```sh
python3 -m venv .venv-map
. .venv-map/bin/activate
pip install -r mapping-requirements.txt
python3 map_fpga.py inventory
python3 map_fpga.py lut-map
```

`inventory` exports the tile grid, tile types, basic elements and ports, programmable interconnect points (PIPs), fixed nodes, clock data, package pin mapping, and the feature-to-fuse tables known to Apicula. A PIP entry is keyed by destination wire and then source wire. `lut-map` resolves every known LUT site to its 16 INIT-bit locations in the decoded frame matrix. Both exports record Apicula's version and database SHA-256. These catalogs describe the imported database. They can be used to select sites for independent device experiments.

```sh
python3 map_fpga.py lut-sweep
python3 map_fpga.py lut-sweep --site X40Y35/LUT2 --out build/mapping/lut-x40y35-lut2
python3 map_fpga.py diff build/mapping/lut-sweep/baseline.fs build/mapping/lut-sweep/init-bit-00.fs
```

The sweep fixes both placement and routing before changing INIT. It packs a baseline, an unchanged control, sixteen one-bit variants, and a four-bit holdout. The report checks for 16 distinct one-bit changes inside the expected tile and verifies the holdout using the coordinates learned from those variants. Coordinates are zero-based `[row, column]` in Apicula's decoded bitmap. `tile_bit` gives the same location relative to its tile. Headers, footers, and ancillary slots are reported separately from frame bits. Each sweep writes an evidence directory and refuses to overwrite an existing one. For a routed design of your own, use `--routed path/to/routed.json --cell LUTCELL` to choose a placed LUT4.

For another fabric feature, build a baseline and variant with one controlled logical difference and preserve placement and route state wherever the feature allows it. Use a second control run and several sites to distinguish configuration bits from routing churn. The catalog contains Apicula's known routing, clock, I/O, memory, and arithmetic mappings. These sweeps verify packer behavior. A physical measurement is still needed to corroborate a configuration change on silicon.

### Map flip-flop controls and input pulls

```sh
python3 map_fpga.py feature-sweep
```

The probe routes one clock-enabled flip-flop, with its clock driven from package pin 42 through general-purpose routing. Pin 48 supplies data, pin 87 control, and pin 88 clock enable. Pin 15 is the Q output. The sweep repacks one unchanged control, all eight combinations of edge polarity, control timing, and control value, and three input pull configurations. It checks localized and disjoint fuse changes for the five individual settings. Those measurements predict the remaining variants, including a holdout that combines a falling-edge asynchronous set with the input pull-up. A failed prediction still produces the measured evidence file.

### Audit routed interconnect

```sh
python3 map_fpga.py route-audit build/mapping/feature-sweep/routed.json \
  build/mapping/feature-sweep/baseline.fs --strict
```

The audit translates selected nextpnr PIPs and isolation entries into required fuse coordinates. Each reported fuse includes its observed value in the decoded image. Use `--net` to inspect one routed net. `--strict` makes unresolved route records fail the check. Dedicated local links appear as records without explicit bits. The audit checks required asserted bits. Additional asserted bits can be shared by other routes, mux defaults, or fabric settings.

## 3. Decode supported images and emulate their logic

For a published vendor-compiled image, see [Sipeed's LED firmware replay](FIRMWARE-REPLAY.md). It covers global-clock selection, ALU carry behavior, and a local set/reset inversion on the original configuration.

```sh
python3 map_fpga.py replay-probe mapping-evidence/lut-sweep
```

This unpacks the baseline and holdout images, connects their named physical ports to the Tang Nano board wrapper, simplifies the structural Verilog with Yosys, and runs both models on Renode. The test drives all 16 combinations of package pins 42, 48, 87, and 88 and observes pin 15. Expected results come from the original parity truth table and the held-out input combinations.

### Replay flip-flop behavior

The sequential replay uses Apicula 0.36 for decoding. Keep it in a separate environment so the pinned nextpnr and Apicula 0.32 packing stack continues to use its original database.

```sh
python3 -m venv .venv-unpack
.venv-unpack/bin/python -m pip install -r decoder-requirements.txt
python3 map_fpga.py replay-features mapping-evidence/feature-sweep \
  --unpacker .venv-unpack/bin/gowin_unpack
```

Replay checks the primitive emitted at the targeted site before building the model. In testing, Apicula 0.32 reconstructed the falling-edge settings as latches or omitted the requested primitive. Apicula 0.36 resolved the primitive for the tested cases. The stimulus exercises data capture on both edge types, no-edge hold, clock enable, and control with and without a clock transition. The report retains expected and observed pin values for each check. Input pull fuses are verified in the packing experiment. Floating-pad voltage and analog pull strength remain outside the Renode model.

For another supported design, use `unpack` to inspect its structural Verilog. Add an adapter with the module interface in [README.md](README.md) and connect decoded package nets to its logical pins. The build returns a loadable Renode FPGA library. Primitive availability and the decoded netlist determine what can be simulated.

```sh
python3 map_fpga.py unpack my-design.fs --output build/mapping/my-design.v
python3 map_fpga.py build-model my-design.fs --adapter my-adapter.sv
python3 tang.py run --model build/mapping/custom-model/libdecoded.so
```

To compare an attached board with the model, capture hardware input/output vectors under controlled conditions, then supply the chosen input and output pins. This example compares the pad assignment of the supplied LUT probe.

```sh
python3 map_fpga.py correlate build/mapping/boundary/boundary-capture.json \
  --model build/mapping/lut-replay/baseline/libdecoded.so \
  --inputs 42 48 87 88 --outputs 15 --settle-us 20
```

This steps the Renode model by a specified settling interval and compares pad values per sample. It uses only BSDL cells that observe pad levels. It checks logic at discrete states. Timing correlation, internal state, encrypted or unsupported configurations, and timing closure need separate evidence.

## Validation and sources

The archive includes the imported catalog, independent LUT experiments, and the Renode truth-table comparison. The OpenOCD sample command and byte ordering can be exercised against a simulated TAP with `python3 tests/mapping.py --openocd /path/to/openocd`. The real board was unavailable during validation. No live scan, SRAM readback, or physical configuration test was performed.

- Device, connectors, and JTAG test point locations. [Sipeed Tang Nano 20K](https://en.wiki.sipeed.com/hardware/en/tang/tang-nano-20k/nano-20k.html)
- Board connections. [Sipeed 3921 schematic](https://dl.sipeed.com/fileList/TANG/Nano_20K/2_Schematic/Tang_Nano_20K_3921_Schematics.pdf)
- Family IDCODE and IR width. [openFPGALoader device table](https://github.com/trabucayre/openFPGALoader/blob/master/src/part.hpp)
- Vendor BSDL index. [Gowin documentation database](https://www.gowinsemi.com/en/support/database/)
- Segmented scans and instruction selection. [OpenOCD JTAG commands](https://openocd.org/doc-release/html/JTAG-Commands.html)
- Device database and development flow. [Project Apicula](https://github.com/YosysHQ/apicula)
- Flip-flop polarities and control semantics. [Gowin Configurable Function Unit User Guide](https://cdn.gowinsemi.com.cn/UG288E.pdf)
