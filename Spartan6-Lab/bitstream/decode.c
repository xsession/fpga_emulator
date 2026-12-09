/* Export the XC6SLX9 pin connectivity and site configuration from fpgatools. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "model.h"
#include "bit.h"
#include "control.h"
#include "floorplan.h"

static int root(int *parent, int wire)
{
    while (parent[wire] != wire) {
        parent[wire] = parent[parent[wire]];
        wire = parent[wire];
    }
    return wire;
}

static void join(int *parent, int a, int b)
{
    a = root(parent, a);
    b = root(parent, b);
    if (a != b)
        parent[b] = a;
}

static int prefix(const char *text, const char *start)
{
    return strncmp(text, start, strlen(start)) == 0;
}

static int suffix(const char *text, const char *end)
{
    size_t n = strlen(text), m = strlen(end);
    return n >= m && strcmp(text + n - m, end) == 0;
}

/* fpgatools represents these one-to-one site links as switches, even though
   its configuration decoder omits them from the programmed switch list. */
static int site_link(const char *from, const char *to)
{
    return prefix(from, "CLEX") || prefix(to, "CLEX")
        || (prefix(from, "LOGICIN_B") && prefix(to, "LOGICIN")
            && !strcmp(from + strlen("LOGICIN_B"), to + strlen("LOGICIN")))
        || (prefix(from, "IOI_TTERM_NW2B") && prefix(to, "IOI_TTERM_SW2M")
            && !strcmp(from + strlen("IOI_TTERM_NW2B"), to + strlen("IOI_TTERM_SW2M")))
        || (strstr(from, "_IBUF") && strstr(from, "_PINW"))
        || (strstr(to, "_O") && strstr(to, "_PINW"))
        || (prefix(from, "IOI_LOGICINB") && prefix(to, "D1_OLOGIC_SITE"))
        || (suffix(from, "_IBUF0") && !strcmp(to, "D_ILOGIC_IDATAIN_IODELAY"))
        || (suffix(from, "_IBUF1") && !strcmp(to, "D_ILOGIC_IDATAIN_IODELAY_S"))
        || (!strcmp(from, "FABRICOUT_ILOGIC_SITE") && !strcmp(to, "IOI_INTER_LOGICOUT0"))
        || (!strcmp(from, "FABRICOUT_ILOGIC_SITE_S") && !strcmp(to, "IOI_INTER_LOGICOUT7"))
        || (prefix(from, "IOI_INTER_LOGICOUT") && prefix(to, "IOI_LOGICOUT"));
}

struct clock_config {
    unsigned right_word;
    unsigned input0, input1, select_routing, select_invert;
    unsigned async_select, init_out;
};

static const uint8_t *frame(const struct fpga_bits *bits, int row, int major, int minor)
{
    int number = row * FRAMES_PER_ROW + minor;
    for (int i = 0; i < major; ++i)
        number += get_major_minors(XC6SLX9, i);
    return bits->d + number * FRAME_SIZE;
}

/* CLKC occupies the final four words of the center-column frame.
   Configuration words are stored in reverse order, LSB numbering within each. */
static unsigned clock_bit(const uint8_t *minor, int bit)
{
    return (frame_get_pinword(minor + FRAME_SIZE - 2 - (bit / 16) * 2)
            >> (bit % 16)) & 1;
}

static struct clock_config clock_config(struct fpga_model *model, const struct fpga_bits *bits)
{
    struct clock_config config = {0};
    int row = model->die->num_rows / 2;
    int major = xc_die_center_major(model->die);
    const uint8_t *inputs = frame(bits, row, major, 25);
    const int mux_bits[] = {16, 0, 48, 32};
    for (int bit = 0; bit < 4; ++bit) {
        config.input0 |= clock_bit(inputs, mux_bits[bit] + 1) << bit;
        config.input1 |= clock_bit(inputs, mux_bits[bit]) << bit;
    }
    config.async_select = clock_bit(frame(bits, row, major, 26), 1);
    config.init_out = clock_bit(frame(bits, row, major, 27), 17);
    config.select_invert = !clock_bit(frame(bits, row, major, 28), 1);
    /* CLK_E regional direct-pad mux, in the type-2 IOB segment. */
    config.right_word = frame_get_pinword(bits->d + IOB_DATA_START
                                          + model->die->gclk_t2_switches[10] * 2);

    /* The BUFGMUX1 select input comes from LOGICIN_B15 immediately north of
       CLKC. Local INT bits 0..6 of minor 14 and bit 0 of minor 15 form its mux. */
    int y = model->center_y - CENTER_Y_MINUS_1;
    int x = model->center_x - CENTER_ROUTING_O;
    int slot = regular_row_pos(y, model);
    int offset = slot * 8 + (slot >= 8 ? XC6_HCLK_BYTES : 0) + 6;
    row = which_row(y, model);
    major = model->x_major[x];
    config.select_routing = (frame_get_pinword(frame(bits, row, major, 14) + offset) & 0x7f)
                            | ((frame_get_pinword(frame(bits, row, major, 15) + offset) & 1) << 7);
    return config;
}

static void write_clock_config(FILE *out, const struct clock_config *c)
{
    fprintf(out, "clockfield right_iob_word %u\n", c->right_word);
    fprintf(out, "clockfield bufgmux1_i0 %u\n", c->input0);
    fprintf(out, "clockfield bufgmux1_i1 %u\n", c->input1);
    fprintf(out, "clockfield select_routing_bits %u\n", c->select_routing);
    fprintf(out, "clockfield select_invert %u\n", c->select_invert);
    fprintf(out, "clockfield async_select %u\n", c->async_select);
    fprintf(out, "clockfield init_out %u\n", c->init_out);
}

static int write_bram(FILE *out, const struct fpga_config *cfg)
{
    /* The pinned extract_model checks these bits before it decodes routing. */
    static const int required[][4] = {
        {0, 0, 3, 66}, {0, 1, 23, 1034}, {0, 1, 23, 1035},
        {0, 1, 23, 1039}, {2, 0, 3, 66},
    };
    fprintf(out, "idcode %08x\n", (unsigned)cfg->reg[cfg->idcode_reg].int_v);
    for (size_t i = 0; i < sizeof(required) / sizeof(required[0]); ++i) {
        const int *p = required[i];
        int set = frame_get_bit(frame(&cfg->bits, p[0], p[1], p[2]), p[3]);
        fprintf(out, "strict_bit %d %d %d %d %d\n", p[0], p[1], p[2], p[3], set);
    }

    for (int row = 0; row < NUM_ROWS; ++row) {
        for (int site = 0; site < XC6_BRAM16_DEVS_PER_ROW; ++site) {
            int index = row * XC6_BRAM16_DEVS_PER_ROW + site;
            size_t offset = BRAM_DATA_START + index * XC6_BRAM_DATA_FRAMES_PER_DEV * FRAME_SIZE;
            /* The helper clears bits it consumes. Keep the image intact. */
            uint8_t bytes[XC6_BRAM_DATA_FRAMES_PER_DEV * FRAME_SIZE];
            memcpy(bytes, cfg->bits.d + offset, sizeof(bytes));
            bram_init_t init;
            bram_extract_init(&init, bytes);
            fprintf(out, "bram %d %d", row, site);
            for (int word = 0; word < 1024; ++word) {
                unsigned parity = init.parity[word / 128][(word / 8) % 16];
                unsigned data = init.data[word / 16][word % 16];
                fprintf(out, " %05x", data | ((parity >> (2 * (word % 8)) & 3) << 16));
            }
            fputc('\n', out);
        }
    }
    return ferror(out) != 0;
}

static void write_tile_words(FILE *out, const struct fpga_bits *bits,
                             const char *type, int tile, int major, int minor)
{
    /* Local Project Combine bit coordinates count up from the south of a
       configuration row. Each ordinary tile has four 16-bit words. */
    int slot = tile % 16;
    int first = slot * 4 + (slot >= 8);
    const uint8_t *raw = frame(bits, tile / 16, major, minor);
    fprintf(out, "%s %d %d", type, tile, minor);
    for (int word = 0; word < 4; ++word)
        fprintf(out, " %04x", frame_get_pinword(raw + FRAME_SIZE - 2 * (1 + first + word)));
    fputc('\n', out);
}

static int write_clock_words(FILE *out, const struct fpga_bits *bits)
{
    const int center = xc_die_center_major(xc_die_info(XC6SLX9));
    const int minors[] = {12, 13, 18, 19, 22, 25, 26, 27, 28, 30};
    for (int tile = 0; tile < NUM_ROWS * 16; ++tile) {
        write_tile_words(out, bits, "spine", tile, XC6_NULL_MAJOR, 3);
        for (size_t i = 0; i < sizeof(minors) / sizeof(minors[0]); ++i)
            write_tile_words(out, bits, "main", tile, center, minors[i]);
    }

    /* CLK_E is preceded by 14 east-edge IOB rows of 128 bits each. */
    const int first = 14 * 128 / 16;
    for (int word = 0; word < 384 / 16; ++word)
        fprintf(out, "east %d %04x\n", word,
                frame_get_pinword(bits->d + IOB_DATA_START + (IOB_WORDS - 1 - first - word) * 2));
    return ferror(out) != 0;
}

static int write_block_words(FILE *out, const struct fpga_bits *bits)
{
    /* Configuration majors for the two XC6SLX9 BRAM columns and its DSP column. */
    for (int tile = 0; tile < NUM_ROWS * 16; ++tile) {
        for (int minor = 22; minor <= 24; ++minor) {
            write_tile_words(out, bits, "bram0", tile, 4, minor);
            write_tile_words(out, bits, "bram1", tile, 14, minor);
            if (minor != 24)
                write_tile_words(out, bits, "dsp", tile, 7, minor);
        }
    }
    return ferror(out) != 0;
}

/* Fixed connections and enabled buffer passthroughs on the supported GCLK1
   path. The regional pad selection and BUFGMUX are independently decoded. */
static int clock_link(const char *from, const char *to)
{
    static const char *const pairs[][2] = {
        {"REGH_DSP_IN_CKPIN1", "REGH_DSP_OUT_CKPIN1"},
        {"CLKC_GCLK1", "I0_GCLK_SITE1"},
        {"CLKC_GCLK0", "I1_GCLK_SITE1"},
        {"CLKC_SEL1_PLL", "S_GCLK_SITE1"},
        {"O_GCLK_SITE1", "CLKC_GCLK_MAIN1"},
        {"CLKV_GCLK_MAIN1", "CLKV_MIDBUF_GCLK1"},
        {"CLKV_MIDBUF_GCLK1", "CLKV_GCLK_MAIN1_BUF"},
        {"CLKV_GCLKH_R1", "I_BUFH_RIGHT_SITE1"},
        {"I_BUFH_RIGHT_SITE1", "O_BUFH_RIGHT_SITE1"},
        {"O_BUFH_RIGHT_SITE1", "CLKV_BUFH_RIGHT_R1"},
    };
    for (size_t i = 0; i < sizeof(pairs) / sizeof(pairs[0]); ++i)
        if (!strcmp(from, pairs[i][0]) && !strcmp(to, pairs[i][1]))
            return 1;
    return 0;
}

static int clock_anchor(const char *name)
{
    static const char *const names[] = {
        "RTERM_IOB_IBUF1", "IOI_RTERM_CLKPIN1", "REGH_DSP_IN_CKPIN1",
        "REGH_DSP_OUT_CKPIN1", "REGH_RTERM_CLKPIN1", "REGH_RTERM_CKPIN1",
        "CLKC_CKLR1", "CLKC_GCLK1", "CLKC_SEL1_PLL", "S_GCLK_SITE1",
        "I0_GCLK_SITE1", "I1_GCLK_SITE1", "O_GCLK_SITE1", "CLKC_GCLK_MAIN1",
        "CLKV_GCLK_MAIN1_BUF", "CLKV_GCLKH_MAIN1_FOLD", "CLKV_GCLKH_R1",
        "CLKV_BUFH_RIGHT_R1", "HCLK_GCLK1",
    };
    for (size_t i = 0; i < sizeof(names) / sizeof(names[0]); ++i)
        if (!strcmp(name, names[i]))
            return 1;
    return 0;
}

static int across(struct fpga_model *model, int *base, FILE *out,
                  const struct clock_config *clock)
{
    const int width = model->x_width;
    const int count = model->y_height * width;
    for (int i = 0; i < count; ++i)
        base[i + 1] = base[i] + model->tiles[i].num_conn_point_names;
    int *parent = malloc((size_t)base[count] * sizeof(*parent));
    if (!parent)
        return 1;
    for (int i = 0; i < base[count]; ++i)
        parent[i] = i;

    int used_switches = 0, site_links = 0;
    for (int t = 0; t < count; ++t) {
        struct fpga_tile *tile = &model->tiles[t];
        for (int i = 0; i < tile->num_conn_point_names; ++i) {
            int end = (i + 1 == tile->num_conn_point_names) ? tile->num_conn_point_dests
                                                           : tile->conn_point_names[2 * (i + 1)];
            for (int j = tile->conn_point_names[2 * i]; j < end; ++j) {
                int y, x;
                str16_t name;
                fpga_conn_dest(model, t / width, t % width, j, &y, &x, &name);
                int dst = fpga_connpt_find(model, y, x, name, NULL, NULL);
                if (dst == NO_CONN) {
                    free(parent);
                    return 1;
                }
                join(parent, base[t] + i, base[y * width + x] + dst);
            }
        }
        for (int j = 0; j < tile->num_switches; ++j) {
            uint32_t sw = tile->switches[j];
            int from = SW_FROM_I(sw), to = SW_TO_I(sw);
            int programmed = (sw & SWITCH_USED) != 0;
            const char *source = strarray_lookup(&model->str, CONNPT_STR16(tile, from));
            const char *sink = strarray_lookup(&model->str, CONNPT_STR16(tile, to));
            if (!programmed && !site_link(source, sink) && !clock_link(source, sink))
                continue;
            join(parent, base[t] + from, base[t] + to);
            used_switches += programmed;
            site_links += !programmed;
        }
    }

    /* fpgatools exposes the endpoints of this regional mux without an edge.
       Add the P94 edge only when the two selection bits are 01. */
    if ((clock->right_word & 0x28) == 0x20) {
        const int y = 32, x = 43;
        int source = fpga_connpt_find(model, y, x,
                     strarray_find(&model->str, "RTERM_IOB_IBUF1"), NULL, NULL);
        int sink = fpga_connpt_find(model, y, x,
                   strarray_find(&model->str, "IOI_RTERM_CLKPIN1"), NULL, NULL);
        if (source == NO_CONN || sink == NO_CONN) {
            free(parent);
            return 1;
        }
        join(parent, base[y * width + x] + source, base[y * width + x] + sink);
    }
    write_clock_config(out, clock);
    fprintf(out, "switches %d\n", used_switches);
    fprintf(out, "site_links %d\n", site_links);
    for (int t = 0; t < count; ++t) {
        struct fpga_tile *tile = &model->tiles[t];
        const int y = t / width, x = t % width;
#ifdef S6_HARD_BLOCK_WIRES
        int block_column = is_atx(X_FABRIC_BRAM_ROUTING_COL | X_FABRIC_MACC_ROUTING_COL, model, x);
#endif
        for (int j = 0; j < tile->num_conn_point_names; ++j) {
            const char *name = strarray_lookup(&model->str, CONNPT_STR16(tile, j));
            int net = root(parent, base[t] + j);
            int power = strstr(name, "_VCC_TIEOFF") || !strcmp(name, "VCC_WIRE");
            if (power || strstr(name, "_GND_TIEOFF") || !strcmp(name, "GND_WIRE"))
                fprintf(out, "tie %d %d\n", net, power);
#ifdef S6_HARD_BLOCK_WIRES
            if (block_column && (prefix(name, "LOGICIN_B") || !strcmp(name, "SR0")))
                fprintf(out, "hardwire %d %d %s %d\n", y, x, name, net);
#endif
            if (clock_anchor(name) || (y == model->center_y - CENTER_Y_MINUS_1
                && x == model->center_x - CENTER_ROUTING_O && !strcmp(name, "LOGICIN_B15")))
                fprintf(out, "clock %d %d %s %d\n", y, x, name, net);
        }
        for (int d = 0; d < tile->num_devs; ++d) {
            struct fpga_device *dev = &tile->devs[d];
            if (!dev->instantiated || (dev->type != DEV_LOGIC && dev->type != DEV_IOB))
                continue;
            int idx = fdev_typeidx(model, y, x, d);
            if (dev->type == DEV_IOB) {
                const char *pkg_pin = fpga_iob_sitename(model, y, x, idx);
                if (pkg_pin)
                    fprintf(out, "package %s %d %d %d\n", pkg_pin, y, x, idx);
            }
            for (int p = 0; p < dev->num_pinw_total; ++p) {
                if (dev->pinw[p] == STRIDX_NO_ENTRY)
                    continue;
                int wire = fpga_connpt_find(model, y, x, dev->pinw[p], NULL, NULL);
                if (wire != NO_CONN)
                    fprintf(out, "pin %d %d %s %d %s %d\n", y, x, fdev_type2str(dev->type), idx,
                            fdev_pinw_idx2str(dev->type, p), root(parent, base[t] + wire));
            }
        }
    }
    free(parent);
    return ferror(out) != 0;
}

int main(int argc, char **argv)
{
    if (argc != 4) {
        fprintf(stderr, "Usage: %s IMAGE.bit FLOORPLAN.json WIRES.txt\n"
                        "       %s IMAGE.bit [--bram|--clock-words|--block-words] WORDS.txt\n",
                        argv[0], argv[0]);
        return 2;
    }
    struct fpga_config cfg;
    FILE *image = fopen(argv[1], "rb");
    if (!image) {
        perror(argv[1]);
        return 1;
    }
    int rc = read_bitfile(&cfg, image, 0);
    fclose(image);
    if (rc || cfg.bits.len != BITS_LEN || cfg.idcode_reg < 0 ||
        (cfg.reg[cfg.idcode_reg].int_v & IDCODE_MASK) != XC6SLX9) {
        fprintf(stderr, "Expected an XC6SLX9 configuration.\n");
        free_config(&cfg);
        return 1;
    }
    if (!strcmp(argv[2], "--bram") || !strcmp(argv[2], "--clock-words")
        || !strcmp(argv[2], "--block-words")) {
        FILE *words = fopen(argv[3], "w");
        if (!words) {
            perror(argv[3]);
            free_config(&cfg);
            return 1;
        }
        if (!strcmp(argv[2], "--bram"))
            rc = write_bram(words, &cfg);
        else if (!strcmp(argv[2], "--clock-words"))
            rc = write_clock_words(words, &cfg.bits);
        else
            rc = write_block_words(words, &cfg.bits);
        if (fclose(words))
            rc = 1;
        free_config(&cfg);
        return rc;
    }
    struct fpga_model model;
    rc = fpga_build_model(&model, XC6SLX9, TQG144);
    if (rc) {
        free_config(&cfg);
        return 1;
    }
    const struct clock_config clock = clock_config(&model, &cfg.bits);
    rc = extract_model(&model, &cfg.bits);
    FILE *plan = NULL, *wires = NULL;
    int *base = NULL;
    if (!rc) {
        plan = fopen(argv[2], "w");
        wires = fopen(argv[3], "w");
        base = calloc((size_t)model.x_width * model.y_height + 1, sizeof(*base));
        if (!plan || !wires || !base)
            rc = 1;
        else
            rc = write_floorplan(plan, &model, FP_DEFAULT) || across(&model, base, wires, &clock);
    }
    if (plan && fclose(plan))
        rc = 1;
    if (wires && fclose(wires))
        rc = 1;
    free(base);
    fpga_free_model(&model);
    free_config(&cfg);
    return rc != 0;
}
