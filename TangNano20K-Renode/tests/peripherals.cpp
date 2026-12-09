#include "spi.hpp"
#include "rgb_lcd.hpp"
#include <cassert>
#include <filesystem>
#include <iterator>

template<class Device>
struct SpiTest {
    explicit SpiTest(Device& peripheral) : device(peripheral) {}

    uint8_t exchange(uint8_t value)
    {
        uint8_t result = 0;
        for (int bit = 7; bit >= 0; --bit) {
            const bool mosi = (value >> bit) & 1;
            wire.update(false, false, mosi, device);
            result = uint8_t((result << 1) | wire.update(false, true, mosi, device));
            wire.update(false, false, mosi, device);
        }
        return result;
    }

    void select(bool state)
    {
        wire.update(!state, false, true, device);
    }

    Device& device;
    SpiWire<Device> wire;
};

int main(int argc, char** argv)
{
    assert(argc == 2);
    const auto base = std::filesystem::path(argv[1]);
    SpiNor flash;
    SpiTest flash_bus(flash);
    flash_bus.select(true);
    flash_bus.exchange(0x9f);
    assert(flash_bus.exchange(0) == 0xef);
    assert(flash_bus.exchange(0) == 0x40);
    assert(flash_bus.exchange(0) == 0x17);
    flash_bus.select(false);

    auto write_enable = [&]() {
        flash_bus.select(true);
        flash_bus.exchange(0x06);
        flash_bus.select(false);
        flash_bus.select(true);
        flash_bus.exchange(0x05);
        assert(flash_bus.exchange(0) == 2);
        flash_bus.select(false);
    };
    auto address = [&](uint8_t command, uint8_t low) {
        flash_bus.select(true);
        flash_bus.exchange(command);
        flash_bus.exchange(0);
        flash_bus.exchange(0x10);
        flash_bus.exchange(low);
    };
    write_enable();
    address(0x02, 0xff);
    flash_bus.exchange(0xa6);
    flash_bus.exchange(0x5c);
    flash_bus.select(false);
    address(0x03, 0xff);
    assert(flash_bus.exchange(0) == 0xa6);
    assert(flash_bus.exchange(0) == 0xff);
    flash_bus.select(false);
    address(0x0b, 0);
    flash_bus.exchange(0);
    assert(flash_bus.exchange(0) == 0x5c);
    flash_bus.select(false);
    address(0x02, 0);
    flash_bus.exchange(0);
    flash_bus.select(false);
    address(0x03, 0);
    assert(flash_bus.exchange(0) == 0x5c);
    flash_bus.select(false);
    write_enable();
    address(0x20, 0);
    flash_bus.select(false);
    address(0x03, 0xff);
    assert(flash_bus.exchange(0) == 0xff);
    flash_bus.select(false);

    const auto image_path = base / "card.img";
    {
        std::ofstream output(image_path, std::ios::binary);
        for (uint32_t i = 0; i < 1024; ++i) output.put(char((i & 255) ^ (i >= 512 ? 0x55 : 0)));
    }
    SdSpi card;
    SpiTest sd_bus(card);
    assert(card.mount(image_path.c_str()));
    auto command = [&](uint8_t op, uint32_t argument) {
        sd_bus.select(true);
        sd_bus.exchange(0x40 | op);
        for (int bit = 24; bit >= 0; bit -= 8) sd_bus.exchange(uint8_t(argument >> bit));
        sd_bus.exchange(op == 0 ? 0x95 : 0x87);
        assert(sd_bus.exchange(0xff) == 0xff);
        return sd_bus.exchange(0xff);
    };
    assert(command(0, 0) == 1);
    sd_bus.select(false);
    assert(command(8, 0x1aa) == 1);
    assert(sd_bus.exchange(0xff) == 0);
    assert(sd_bus.exchange(0xff) == 0);
    assert(sd_bus.exchange(0xff) == 1);
    assert(sd_bus.exchange(0xff) == 0xaa);
    sd_bus.select(false);
    assert(command(55, 0) == 1);
    sd_bus.select(false);
    assert(command(41, 0x40000000) == 0);
    sd_bus.select(false);
    assert(command(58, 0) == 0);
    assert(sd_bus.exchange(0xff) == 0xc0);
    sd_bus.select(false);
    assert(command(17, 1) == 0);
    assert(sd_bus.exchange(0xff) == 0xff);
    assert(sd_bus.exchange(0xff) == 0xfe);
    for (unsigned i = 0; i < 512; ++i) assert(sd_bus.exchange(0xff) == ((i & 255) ^ 0x55));
    sd_bus.select(false);
    assert(command(17, 2) == 0x20);
    sd_bus.select(false);
    card.eject();
    sd_bus.select(true);
    assert(sd_bus.exchange(0xff) == 0xff);
    sd_bus.select(false);

    RgbLcd lcd;
    lcd.configure(2, 1, true);
    auto sample = [&](bool sync, bool active, uint16_t color) {
        lcd.sample(false, sync, active, color);
        lcd.sample(true, sync, active, color);
    };
    const auto frame = base / "frame.ppm";
    sample(1, 0, 0); sample(0, 1, 0xf800); sample(0, 1, 0x07e0);
    sample(0, 0, 0); sample(1, 0, 0);
    assert(lcd.save(frame.c_str()));
    std::ifstream input(frame, std::ios::binary);
    const std::string pixels{std::istreambuf_iterator<char>(input), {}};
    assert(pixels == std::string("P6\n2 1\n255\n") + std::string("\xff\0\0\0\xff\0", 6));
}
