#!/usr/bin/env python3
"""Fetch vendor-made test images that cannot be shipped with this repository.

The files are public on GitHub but carry no licence of their own, so they are not copied here. This
script downloads each one at a fixed commit into a directory of your choice and checks
its SHA-256. Point FPGA_PUBLIC_IMAGES at that directory to run the tests that use them.

    python3 tools/public_images.py /path/to/public-images
"""
import hashlib
from pathlib import Path
import sys
import urllib.parse
import urllib.request

# name here: (repository, commit, path in the repository, SHA-256)
FILES = {
    'virtex2p-keyb/keyb.bit': ('omnimorpheus/PS2-keyboard', 'a61636eb74a32064d7539653861c46c92d10c9a1', 'ISE Project/keyb.bit',
                               'bb4cecbe4ac522dfbbd0612ac217b72e763dcd4865134a9c78eeb3bddd63e696'),
    'virtex2p-keyb/keyb.v': ('omnimorpheus/PS2-keyboard', 'a61636eb74a32064d7539653861c46c92d10c9a1', 'ISE Project/keyb.v',
                             'a79a9c569329c6fa4e44f09e5fe276947e064af9e341aa01b3122d3eb49715c6'),
    'virtex2p-keyb/pins.ucf': ('omnimorpheus/PS2-keyboard', 'a61636eb74a32064d7539653861c46c92d10c9a1', 'ISE Project/mycons.ucf',
                               'c1866e3d4704d9fb14463893ed3f868d76c792e56fd01447cbb19f7751ac8987'),
    'virtex2p-text/mylab4.bit': ('omnimorpheus/Text-Display', 'd619f1403dd9f1b2f89b56ca66812fc399d1586b', 'final/lab4/mylab4.bit',
                                 '8c61480138fb39914ebcf5a2eb42840c72f4ee71fe6c8e9cff8865fd3840aaae'),
    'virtex2p-text/pins.ucf': ('omnimorpheus/Text-Display', 'd619f1403dd9f1b2f89b56ca66812fc399d1586b', 'final/lab4/lb4ucf.ucf',
                               '741cc53f237e7a3a43917fd921065e2d3fd416d14ea01906126f107bbf196268'),
    'virtex2p-text/mylab4.v': ('omnimorpheus/Text-Display', 'd619f1403dd9f1b2f89b56ca66812fc399d1586b', 'final/lab4/mylab4.v',
                               'a63b9fb8be3b6738995eab3d0fff352d79ae01472be8d2dcb84a922efe374e8d'),
    'virtex2p-text/vga.v': ('omnimorpheus/Text-Display', 'd619f1403dd9f1b2f89b56ca66812fc399d1586b', 'final/lab4/vga.v',
                            '127431a49487827efff7d5624f75cb85b6c3d56505ebfc869eb9c75b5c97343b'),
    'virtex2p-text/keyb.v': ('omnimorpheus/Text-Display', 'd619f1403dd9f1b2f89b56ca66812fc399d1586b', 'final/lab4/keyb.v',
                             '6757433765fd9663ed6ad0127812b647f12666ca2d6431e05009edaaecf27c87'),
    'virtex2p-text/font_rom.mif': ('omnimorpheus/Text-Display', 'd619f1403dd9f1b2f89b56ca66812fc399d1586b', 'final/lab4/font_rom.mif',
                                   'c1ca6b8ee51fcc2ef2d537f0f560c8b16f6e5c2adace539d6e6e0944ff55e0bf'),
    'virtex4-ml401/system.bit': ('tmatsuya/milkymist-ml401', '8886e6385eebdccdbd7be792fc3ea2c52bbcfbac', 'ml401_caches_synplify.bit',
                                 'f838ae4361badbba120f027d3f446dbc5058735fcdede906d36b2ea5aa9392c0'),
    'virtex4-ml401/pins.ucf': ('tmatsuya/milkymist-ml401', '8886e6385eebdccdbd7be792fc3ea2c52bbcfbac',
                               'boards/xilinx-ml401/synthesis/common.ucf',
                               'ba2b8285fef4c202c9ff7e177207d7923b56a1d897c79d04530d160bf2827028'),
}


def present(root, prefix):
    """True when every file under a prefix is there with the right contents."""
    names = [name for name in FILES if name.startswith(prefix)]
    return bool(names) and all((Path(root) / name).is_file() and
                               hashlib.sha256((Path(root) / name).read_bytes()).hexdigest() == FILES[name][3] for name in names)


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    root = Path(sys.argv[1])
    for name, (repository, commit, path, digest) in FILES.items():
        target = root / name
        if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
            continue
        url = f'https://raw.githubusercontent.com/{repository}/{commit}/{urllib.parse.quote(path)}'
        data = urllib.request.urlopen(url, timeout=60).read()
        if hashlib.sha256(data).hexdigest() != digest:
            raise SystemExit(f'{url}: unexpected contents')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        print(f'{name}: {len(data)} bytes')


if __name__ == '__main__':
    main()
