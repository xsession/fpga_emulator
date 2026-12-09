library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;
use std.env.all;

entity video_reference is
    generic (frame_pixels : positive := 1056 * 628);
end entity;
architecture bench of video_reference is
    subtype byte_t is std_logic_vector(7 downto 0);
    signal clk : std_logic := '0';
    signal command : std_logic_vector(31 downto 0) := (others => '0');
    signal addr : std_logic_vector(18 downto 0);
    signal dio : byte_t;
    signal rgb : std_logic_vector(11 downto 0);
    signal fifo_ack, hs, vs, ce, oe, we, we_delayed : std_logic;
    signal cursor_x : unsigned(10 downto 0) := (others => '1');
    signal cursor_y : unsigned(9 downto 0) := (others => '1');
    signal bank : unsigned(7 downto 0) := (others => '0');
    signal fifo_empty : std_logic;
    signal capture_probe : byte_t := (others => '0');
begin
    clk <= not clk after 2500 ps;
    fifo_empty <= '0' when command(29 downto 28) = "01" else '1';
    dut : entity work.VgaSram port map (
        clk_200 => clk, fifo_empty => fifo_empty, fifo_rd_en => fifo_ack,
        fifo_x_out => command(27 downto 18), fifo_y_out => command(17 downto 8),
        fifo_data_out => command(7 downto 0), cursorX => cursor_x, cursorY => cursor_y,
        current_colormap => bank, ad => addr, dio => dio, we_n => we, oe_n => oe, ce_n => ce,
        vga_hsync => hs, vga_vsync => vs,
        vga_red => rgb(11 downto 8), vga_green => rgb(7 downto 4), vga_blue => rgb(3 downto 0));

    board_inputs : process(clk)
        variable phase : natural range 0 to 4 := 0;
    begin
        if rising_edge(clk) then
            if command(29 downto 28) = "10" then bank <= unsigned(command(7 downto 0)); end if;
            if command(29 downto 28) = "11" then
                cursor_x <= unsigned(command(10 downto 0));
                cursor_y <= unsigned(command(20 downto 11));
            end if;
            -- Passive probes infer the write hold interval and read-capture
            -- phase from the upstream controller's five-clock bus protocol.
            we_delayed <= we;
            if phase = 2 then
                if oe = '0' and we = '1' then capture_probe <= dio;
                else capture_probe <= (others => '0'); end if;
            end if;
            phase := (phase + 1) mod 5;
        end if;
    end process;

    -- Independent four-state board memory driven from the upstream inout port.
    board_ram : process(addr, ce, oe, we, dio)
        type mem_t is array(0 to 2**19-1) of byte_t;
        type ram_ptr is access mem_t;
        variable mem : ram_ptr := new mem_t;
        variable loaded, open_write : boolean := false;
        variable saved_addr : natural := 0;
        variable saved_data : byte_t;
        file hexfile : text open read_mode is "frame.hex";
        variable row : line;
        variable idx : natural := 0;
        variable b : byte_t;
    begin
        if not loaded then
            while not endfile(hexfile) loop
                readline(hexfile, row);
                while row.all'length > 0 loop
                    hread(row, b);
                    mem(idx) := b;
                    idx := idx + 1;
                end loop;
            end loop;
            assert idx = 2**19 report "Incomplete SRAM fixture" severity failure;
            loaded := true;
        end if;
        if ce = '0' and we = '0' and not is_x(addr) then
            open_write := true;
            saved_addr := to_integer(unsigned(addr));
            saved_data := dio;
        elsif open_write then
            mem(saved_addr) := saved_data;
            open_write := false;
        end if;
        if ce = '0' and oe = '0' and we = '1' and not is_x(addr) then
            dio <= mem(to_integer(unsigned(addr)));
        else
            dio <= (others => 'Z');
        end if;
    end process;

    monitor : process
        file stimulus : text open read_mode is "drives.txt";
        file samples : text open write_mode is "pins.txt";
        file trace : text open write_mode is "frame.txt";
        variable row : line;
        variable at_edge, n : natural := 0;
        variable word, result, mask : std_logic_vector(31 downto 0);
        variable event, need_sample : boolean;
        variable ram_drive, fpga_drive : std_logic;
        variable known : byte_t;
    begin
        readline(stimulus,row); read(row,at_edge); hread(row,word);
        for edge in 1 to 10*frame_pixels loop
            wait until falling_edge(clk);
            n := edge;
            event := n = at_edge;
            need_sample := n > 5*frame_pixels and n mod 5 = 0;
            if event then command <= word; end if;
            if event or need_sample then
                wait for 1 ps;
                if event then
                    result := (others => '0');
                    for i in dio'range loop
                        if dio(i) = '1' or dio(i) = '0' then known(i) := '1'; else known(i) := '0'; end if;
                    end loop;
                    ram_drive := not ce and not oe and we;
                    fpga_drive := not we or not we_delayed;
                    case word(31 downto 30) is
                        when "01" =>
                            result := ram_drive & fpga_drive & ce & oe & we & to_01(dio,'0') & addr;
                            -- to_01 maps a whole vector if any bit is unknown;
                            -- preserve every individually known lane.
                            for i in dio'range loop result(i+19) := to_01(dio(i),'0'); end loop;
                            mask := "11111" & known & "1111111111111111111";
                        when "10" =>
                            result(26) := fifo_ack;
                            result(25) := ram_drive and fpga_drive;
                            assert result(25) = '0' report "Unexpected simultaneous drive" severity failure;
                            result(23 downto 16) := known;
                            result(15 downto 8) := std_logic_vector(bank);
                            result(7 downto 0) := capture_probe;
                            mask := x"07ffffff";
                        when others =>
                            result(13 downto 0) := vs & hs & rgb;
                            mask := x"00003fff";
                    end case;
                    assert not is_x(result and mask) report "Unknown reference output at edge " & integer'image(n) severity failure;
                    write(row, n); write(row, string'(" ")); hwrite(row,result);
                    write(row, string'(" ")); hwrite(row,mask); writeline(samples,row);
                    if not endfile(stimulus) then
                        readline(stimulus,row); read(row,at_edge); hread(row,word);
                    end if;
                end if;
                if need_sample then
                    assert not is_x(vs & hs & rgb) report "Unknown pixel" severity failure;
                    hwrite(row, "00" & vs & hs & rgb); writeline(trace, row);
                end if;
            end if;
        end loop;
        finish;
    end process;
end architecture;
