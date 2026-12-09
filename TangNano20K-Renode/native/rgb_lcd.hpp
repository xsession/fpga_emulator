#pragma once

#include <cstdint>
#include <fstream>
#include <vector>

// A digital sink for the optional RGB565 panel connected to the 40-pin FPC.
class RgbLcd {
public:
    void configure(unsigned columns, unsigned rows, bool sync_high)
    {
        width = columns;
        height = rows;
        active_high = sync_high;
        reset();
    }

    void reset()
    {
        building.clear();
        frame.clear();
        last_vsync = in_frame = last_clock = data_enabled = invalid = false;
        line_pixels = lines = 0;
    }

    void sample(bool clock, bool vsync, bool de, uint16_t pixel)
    {
        if (width == 0) return;
        const bool sync = vsync == active_high;
        if (sync && !last_vsync) {
            finish_line();
            if (in_frame && !invalid && lines == height && building.size() == width * height * 3)
                frame.swap(building);
            building.clear();
            line_pixels = lines = 0;
            data_enabled = invalid = false;
            in_frame = true;
        }
        last_vsync = sync;
        if (clock && !last_clock && in_frame && !sync) {
            if (de) {
                if (++line_pixels > width || lines >= height) invalid = true;
                if (!invalid) {
                    building.push_back(uint8_t(((pixel >> 11) & 31) * 255 / 31));
                    building.push_back(uint8_t(((pixel >> 5) & 63) * 255 / 63));
                    building.push_back(uint8_t((pixel & 31) * 255 / 31));
                }
                data_enabled = true;
            } else {
                finish_line();
            }
        }
        last_clock = clock;
    }

    bool save(const char* path) const
    {
        if (frame.empty()) return false;
        std::ofstream output(path, std::ios::binary | std::ios::trunc);
        output << "P6\n" << width << " " << height << "\n255\n";
        return bool(output.write(reinterpret_cast<const char*>(frame.data()), frame.size()));
    }

    explicit operator bool() const { return width != 0; }

private:
    void finish_line()
    {
        if (!data_enabled) return;
        if (line_pixels != width) invalid = true;
        ++lines;
        line_pixels = 0;
        data_enabled = false;
    }

    unsigned width = 0, height = 0, line_pixels = 0, lines = 0;
    bool active_high = true, last_vsync = false, in_frame = false;
    bool last_clock = false, data_enabled = false, invalid = false;
    std::vector<uint8_t> building, frame;
};
