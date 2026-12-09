"""Lower reachable Spartan-6 slice and I/O functions into Verilog."""

from collections import defaultdict
import json
import re

from .clock import decode_clock


def lut_table(expression, width):
    """Read fpgatools' sum-of-products notation without executing input text."""
    split = re.fullmatch(r"\(A6\+~A6\)\*\((.+)\)", expression)
    if split:
        expression = split[1]
    if expression in ("0", "1"):
        return ((1 << (1 << width)) - 1) if expression == "1" else 0
    table = 0
    for term in expression.split("+"):
        factors = []
        for factor in term.split("*"):
            literal = re.fullmatch(r"(~?)A([1-6])", factor)
            if not literal or int(literal[2]) > width:
                raise ValueError(f"Unsupported LUT expression {expression!r}")
            factors.append((int(literal[2]) - 1, not literal[1]))
        for address in range(1 << width):
            if all(bool(address & (1 << i)) == level for i, level in factors):
                table |= 1 << address
    return table


def used_inputs(table, width):
    return [i for i in range(width)
            if any((table >> a ^ table >> (a ^ (1 << i))) & 1 for a in range(1 << width))]


class Fabric:
    def __init__(self, floorplan, connections, pads):
        self.plan = json.loads(floorplan.read_text())
        self.devices = defaultdict(dict)
        for record in self.plan["devices"]:
            config = record.copy()
            site = tuple(config.pop(k) for k in ("y", "x", "dev", "dev_idx"))
            self.devices[site].update(config)

        self.pins = defaultdict(dict)
        self.ties = defaultdict(set)
        self.packages = {}
        clock_fields = {}
        clock_anchors = {}
        self.clock_loads = set()
        self.route_stats = {}
        self.drivers = defaultdict(list)
        self.cells = set()
        self.body = {}
        self.declared = {}
        for line in connections.read_text().splitlines():
            kind, *items = line.split()
            if kind == "pin":
                y, x, device, i, name, net = items
                self.pins[int(y), int(x), device, int(i)][name] = int(net)
            elif kind == "package":
                name, y, x, i = items
                self.packages[name] = (int(y), int(x), "IOB", int(i))
            elif kind == "tie":
                net, value = map(int, items)
                self.ties[net].add(value)
            elif kind == "clock":
                y, x, wire, net = items
                clock_anchors[int(y), int(x), wire] = int(net)
            elif kind == "clockfield":
                name, value = items
                clock_fields[name] = int(value)
            else:
                self.route_stats[kind] = int(items[0])

        self.pads = pads
        clock_pin = self.packages[pads["clk"]]
        if self.devices[clock_pin].get("imux") != "I":
            raise ValueError("Unexpected clock pad configuration.")
        self.clock_net, self.clock_route = decode_clock(
            pads["clk"], clock_pin, self.pins[clock_pin]["I"], clock_fields, clock_anchors,
            [sw for net in self.plan["nets"] for sw in net],
        )
        self.assign("bufgmux1_i0", "clk")
        self.assign("gclk1", "bufgmux1_i0")
        self.primary = {self.clock_net: "gclk1"}

        reset_pin = self.packages[pads["reset_"]]
        reset_mode = self.devices[reset_pin].get("imux")
        if reset_mode not in ("I_B", "I"):
            raise ValueError("Unsupported reset input polarity.")
        self.primary[self.pins[reset_pin]["I"]] = "~reset_n" if reset_mode == "I_B" else "reset_n"
        for site, pinout in self.pins.items():
            if site[2] != "LOGIC":
                continue
            cfg = self.devices[site]
            for i in "ABCD":
                for port, enabled in ((i, cfg.get(f"{i}6_lut_str")), (i + "MUX", cfg.get(f"{i}_outmux")),
                                      (i + "Q", cfg.get(f"{i}_ffmux") or cfg.get(f"{i}6_lut_str"))):
                    if enabled:
                        self.drivers[pinout[port]].append((site, port))
            if cfg.get("cout_used"):
                self.drivers[pinout["COUT"]].append((site, "COUT"))

    def signal(self, net):
        if net in self.primary:
            return self.primary[net]
        if net in self.ties:
            levels = self.ties[net]
            if len(levels) != 1 or self.drivers[net]:
                raise ValueError(f"Conflicting constant drivers at component {net}.")
            return f"1'b{next(iter(levels))}"
        drivers = self.drivers[net]
        if len(drivers) != 1:
            endpoints = [(site, p) for site, pins in self.pins.items() for p, n in pins.items() if n == net]
            raise ValueError(f"Expected one driver on component {net}, got {drivers}. Endpoints {endpoints}")
        return self.output(*drivers[0])

    @staticmethod
    def name(site, port):
        return f"s_{site[0]}_{site[1]}_{site[3]}_{port.lower()}"

    def pin(self, site, name):
        return self.signal(self.pins[site][name])

    def cache(self, site, port):
        name = self.name(site, port)
        self.cells.add((site, port))
        return name

    def assign(self, name, expression):
        self.declared[name] = f"wire {name};"
        self.body[name] = f"assign {name} = {expression};"
        return name

    def lut(self, site, loc, width):
        label = f"{loc}{width}"
        name = self.name(site, label)
        if (site, label) in self.cells:
            return name
        self.cache(site, label)
        cfg = self.devices[site]
        expression = cfg[f"{label}_lut_str"]
        if width == 6 and f"{loc}5_lut_str" in cfg:
            # The decoder prints the high half separately when O5 is active.
            # O6 still uses the physical A6 pin to select either half of INIT.
            upper = lut_table(expression, 6) >> 32
            lower = lut_table(cfg[f"{loc}5_lut_str"], 5)
            table = upper << 32 | lower
        else:
            table = lut_table(expression, width)
        mask = used_inputs(table, width)
        if not mask:
            return self.assign(name, f"1'b{table & 1}")
        inputs = [self.pin(site, f"{loc}{i + 1}") if i in mask else "1'b0"
                  for i in reversed(range(width))]
        self.declared[name + "_init"] = (
            f"localparam [{(1 << width) - 1}:0] {name}_init = {1 << width}'h{table:x};"
        )
        return self.assign(name, name + "_init[{" + ", ".join(inputs) + "}]")

    def carry(self, site, count):
        pins = self.pins[site]
        cfg = self.devices[site]
        if count == 0:
            init = cfg.get("precyinit")
            if init == "AX":
                return self.pin(site, "AX")
            if init == "1":
                return "1'b1"
            connected = self.drivers[pins["CIN"]]
            return self.pin(site, "CIN") if connected else "1'b0"
        loc = "ABCD"[count - 1]
        port = f"carry{count}"
        name = self.name(site, port)
        if (site, port) in self.cells:
            return name
        self.cache(site, port)
        propagate = self.lut(site, loc, 6)
        select = cfg.get(f"{loc}_cy0", "X")
        if select not in ("X", "O5"):
            raise ValueError(f"Unexpected carry mux {site} {loc} {select}")
        generate = self.lut(site, loc, 5) if select == "O5" else self.pin(site, f"{loc}X")
        return self.assign(name, f"{propagate} ? {self.carry(site, count - 1)} : {generate}")

    def mux(self, site, loc, select):
        if select in ("O6", "O5"):
            return self.lut(site, loc, int(select[1]))
        if select == "X":
            return self.pin(site, f"{loc}X")
        if select in ("XOR", "CY"):
            index = "ABCD".index(loc)
            if select == "CY":
                return self.carry(site, index + 1)
            return f"({self.lut(site, loc, 6)} ^ {self.carry(site, index)})"
        raise ValueError(f"Unsupported slice mux {site} {loc} {select!r}")

    def output(self, site, port):
        name = self.name(site, port)
        if (site, port) in self.cells:
            return name
        self.cache(site, port)
        cfg = self.devices[site]
        if port == "COUT":
            return self.assign(name, self.carry(site, 4))
        loc = port[0]
        if port.endswith("Q"):
            if self.pins[site]["CLK"] != self.clock_net or cfg.get("clk", "CLK") != "CLK":
                raise ValueError(f"Register at {site} {loc}Q is outside the decoded GCLK1 domain.")
            self.clock_loads.add(site)
            mode = cfg.get(f"{loc}_ff", "FF")
            sync = cfg.get("sync", "ASYNC")
            if mode != "FF" or sync not in ("ASYNC", "SYNC"):
                raise ValueError(f"Unsupported register mode {site} {loc}.")
            enable = self.pin(site, "CE") if cfg.get("ce_used") else "1'b1"
            reset = self.pin(site, "SR") if cfg.get("sr_used") else None
            if reset is not None and reset != "~reset_n":
                raise ValueError(f"Unexpected decoded reset source {reset} at {site}.")
            value = int(cfg.get(f"{loc}_ffsrinit", False))
            data = self.mux(site, loc, cfg.get(f"{loc}_ffmux", "O6"))
            self.declared[name] = f"reg {name} = 1'b{value};"
            sensitivity = " or negedge reset_n" if reset and sync == "ASYNC" else ""
            priority = f"if (!reset_n) {name} <= 1'b{value}; else " if reset else ""
            self.body[name] = f"always @(posedge gclk1{sensitivity}) {priority}if ({enable}) {name} <= {data};"
            return name
        select = cfg.get(f"{loc}_outmux") if port.endswith("MUX") else "O6"
        return self.assign(name, self.mux(site, loc, select))

    def export(self, output):
        mapping = {}
        for i in range(8):
            package_pin = self.pads[f"led<{i}>"]
            site = self.packages[package_pin]
            if not self.devices[site].get("O_used"):
                raise ValueError(f"LED package pin {package_pin} is not a decoded output.")
            net = self.pins[site]["O"]
            self.body[f"led_{i}"] = f"assign led[{i}] = {self.signal(net)};"
            mapping[package_pin] = self.drivers[net][0]
        lines = ["module s6_design(input wire clk, input wire reset_n, output wire [7:0] led);",
                 *self.declared.values(), *self.body.values(), "endmodule", ""]
        output.write_text("\n".join(lines))
        self.clock_route["register_sites_y_x_type_index"] = sorted(self.clock_loads)
        return {"clock_route": self.clock_route, "pad_outputs": mapping,
                "routing": self.route_stats,
                "reachable_flip_flops": sum(port.endswith("Q") for _, port in self.cells),
                "reachable_lut_functions": sum(len(port) == 2 and port[1] in "56" for _, port in self.cells)}
