#pragma once

#include <cstdint>
#include <fstream>
#include <vector>

// Philips I2S. WS changes one rising BCLK edge before the next channel's MSB.
class I2sCapture {
public:
    void configure(uint32_t rate)
    {
        sample_rate = rate;
        reset();
    }

    void reset()
    {
        frames.clear();
        clock_previous = word_select = synchronized = left_ready = false;
        bits = 0;
        word = left = 0;
    }

    void sample(bool clock, bool ws, bool data)
    {
        if (sample_rate == 0) return;
        if (clock && !clock_previous) {
            if (synchronized && bits < 16) {
                word = uint16_t((word << 1) | data);
                if (++bits == 16) {
                    if (!word_select) {
                        left = word;
                        left_ready = true;
                    } else if (left_ready) {
                        if (frames.size() < sample_rate * 20) {
                            frames.push_back(left);
                            frames.push_back(word);
                        }
                        left_ready = false;
                    }
                }
            }
            if (ws != word_select) {
                if (synchronized && bits != 16) left_ready = false;
                word_select = ws;
                synchronized = true;
                bits = 0;
                word = 0;
            }
        }
        clock_previous = clock;
    }

    bool save(const char* path) const
    {
        if (frames.empty()) return false;
        std::ofstream out(path, std::ios::binary | std::ios::trunc);
        auto word32 = [&](uint32_t value) {
            for (int shift = 0; shift < 32; shift += 8) out.put(char(value >> shift));
        };
        auto word16 = [&](uint16_t value) {
            out.put(char(value));
            out.put(char(value >> 8));
        };
        const auto size = uint32_t(frames.size() * sizeof(uint16_t));
        out.write("RIFF", 4);
        word32(size + 36);
        out.write("WAVEfmt ", 8);
        word32(16);
        word16(1);
        word16(2);
        word32(sample_rate);
        word32(sample_rate * 4);
        word16(4);
        word16(16);
        out.write("data", 4);
        word32(size);
        for (auto sample : frames) word16(sample);
        return bool(out);
    }

private:
    uint32_t sample_rate = 0;
    unsigned bits = 0;
    uint16_t word = 0, left = 0;
    bool clock_previous = false, word_select = false, synchronized = false, left_ready = false;
    std::vector<uint16_t> frames;
};
