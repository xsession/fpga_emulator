#pragma once

#include <algorithm>
#include <array>
#include <cstdint>
#include <deque>
#include <fstream>
#include <vector>

// SPI mode 0. A completed MOSI byte determines the next MISO byte.
template<class Device>
struct SpiWire {
    bool update(bool cs_n, bool clock, bool mosi, Device& device)
    {
        if (cs_n) {
            if (selected) device.end();
            reset();
            return true;
        }
        if (!selected) {
            selected = true;
            device.begin();
        }
        if (clock && !previous_clock) {
            input = uint8_t((input << 1) | mosi);
            if (++bits == 8) {
                next = device.exchange(input);
                input = 0;
            }
        }
        if (!clock && previous_clock) {
            if (bits == 8) {
                output = next;
                bits = 0;
            } else {
                output = uint8_t(output << 1);
            }
        }
        previous_clock = clock;
        return (output & 0x80) != 0;
    }

    void reset()
    {
        selected = previous_clock = false;
        input = bits = 0;
        output = next = 0xff;
    }

    bool selected = false;
    bool previous_clock = false;
    uint8_t input = 0, output = 0xff, next = 0xff, bits = 0;
};

class SpiNor {
public:
    static constexpr uint32_t capacity = 8 * 1024 * 1024;

    SpiNor() : memory(capacity, 0xff) {}

    bool load(const char* path)
    {
        std::ifstream input(path, std::ios::binary | std::ios::ate);
        const auto size = input.tellg();
        if (size < 0 || size > capacity) return false;
        std::vector<uint8_t> image(capacity, 0xff);
        input.seekg(0);
        if (!input.read(reinterpret_cast<char*>(image.data()), size)) return false;
        memory.swap(image);
        return true;
    }

    bool save(const char* path) const
    {
        std::ofstream output(path, std::ios::binary | std::ios::trunc);
        return bool(output.write(reinterpret_cast<const char*>(memory.data()), memory.size()));
    }

    void begin()
    {
        offset = 0;
        address = 0;
        command = 0;
        page.clear();
    }

    void end()
    {
        if (offset == 1 && command == 0x06) writable = true;
        if (offset == 1 && command == 0x04) writable = false;
        if (!writable) return;
        if (command == 0x02 && !page.empty()) {
            const uint32_t page_start = address & ~0xffu;
            for (size_t i = 0; i < page.size(); ++i)
                memory[(page_start | ((address + i) & 0xffu)) % capacity] &= page[i];
            writable = false;
        }
        if (command == 0x20 && offset == 4) {
            const uint32_t sector = (address % capacity) & ~0xfffu;
            std::fill_n(memory.begin() + sector, 4096, 0xff);
            writable = false;
        }
    }

    uint8_t exchange(uint8_t input)
    {
        const size_t index = offset++;
        if (index == 0) command = input;
        if (command == 0x9f)
            return index < id.size() ? id[index] : 0xff;
        if (command == 0x05) return writable ? 2 : 0;
        if (command == 0x03 || command == 0x0b || command == 0x02 || command == 0x20) {
            if (index >= 1 && index <= 3) address = (address << 8) | input;
            if ((command == 0x03 && index >= 3) || (command == 0x0b && index >= 4))
                return memory[(address++) % capacity];
            if (command == 0x02 && index >= 4) {
                const auto page_index = (index - 4) % 256;
                if (page_index == page.size()) page.push_back(input);
                else page[page_index] = input;
            }
        }
        return 0xff;
    }

private:
    // Generic 64-Mbit Winbond-compatible profile. Board BOMs can use other parts.
    const std::array<uint8_t, 3> id{0xef, 0x40, 0x17};
    std::vector<uint8_t> memory, page;
    uint32_t address = 0;
    size_t offset = 0;
    uint8_t command = 0;
    bool writable = false;
};

class SdSpi {
public:
    bool mount(const char* path)
    {
        std::ifstream candidate(path, std::ios::binary | std::ios::ate);
        const auto size = candidate.tellg();
        if (size <= 0 || size % 512 != 0) return false;
        sectors = uint64_t(size) / 512;
        image = std::move(candidate);
        idle = true;
        application_command = false;
        begin();
        return true;
    }

    void eject()
    {
        image.close();
        sectors = 0;
        begin();
    }

    void begin()
    {
        length = 0;
        pending.clear();
    }

    void end() {}

    uint8_t exchange(uint8_t value)
    {
        if (sectors == 0) return 0xff;
        if (!pending.empty()) {
            const auto response = pending.front();
            pending.pop_front();
            return response;
        }
        if (length == 0 && (value & 0xc0) != 0x40) return 0xff;
        packet[length++] = value;
        if (length < packet.size()) return 0xff;
        length = 0;
        command();
        return 0xff; // One NCR byte before R1.
    }

private:
    static uint16_t crc16(const std::array<uint8_t, 512>& data)
    {
        uint16_t crc = 0;
        for (auto byte : data) {
            crc ^= uint16_t(byte) << 8;
            for (int bit = 0; bit < 8; ++bit)
                crc = uint16_t((crc << 1) ^ ((crc & 0x8000) ? 0x1021 : 0));
        }
        return crc;
    }

    void command()
    {
        const uint8_t op = packet[0] & 63;
        const uint32_t argument = (uint32_t(packet[1]) << 24) | (uint32_t(packet[2]) << 16) |
            (uint32_t(packet[3]) << 8) | packet[4];
        const bool app = application_command;
        application_command = op == 55;
        switch (op) {
        case 0:
            idle = true;
            pending = {1};
            return;
        case 8:
            pending = {uint8_t(idle), 0, 0, 1, packet[4]};
            return;
        case 55:
            pending = {uint8_t(idle)};
            return;
        case 41:
            if (!app) break;
            idle = (argument & (1u << 30)) == 0;
            pending = {uint8_t(idle)};
            return;
        case 58:
            pending = {uint8_t(idle), uint8_t(idle ? 0x40 : 0xc0), 0xff, 0x80, 0};
            return;
        case 16:
            if (!idle && argument == 512) {
                pending = {0};
                return;
            }
            break;
        case 17:
            if (!idle && argument < sectors) {
                std::array<uint8_t, 512> data{};
                image.clear();
                image.seekg(std::streamoff(argument) * 512);
                if (image.read(reinterpret_cast<char*>(data.data()), data.size())) {
                    pending = {0, 0xff, 0xfe};
                    pending.insert(pending.end(), data.begin(), data.end());
                    const uint16_t crc = crc16(data);
                    pending.push_back(uint8_t(crc >> 8));
                    pending.push_back(uint8_t(crc));
                    return;
                }
            }
            pending = {uint8_t(idle ? 1 : 0x20)};
            return;
        }
        pending = {uint8_t((idle ? 1 : 0) | 4)};
    }

    std::ifstream image;
    uint64_t sectors = 0;
    bool idle = true, application_command = false;
    std::array<uint8_t, 6> packet{};
    size_t length = 0;
    std::deque<uint8_t> pending;
};
