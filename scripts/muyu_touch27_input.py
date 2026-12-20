"""Stage the pinned Tianma firmware embedded in the lock-screen-tested v3 image."""
import argparse
import hashlib
from pathlib import Path
import runpy
import tempfile
from urllib.request import urlopen

FIRMWARE_SHA256 = '358d7115e8be27926d57aaffbf2d0313edb810cc6b532869d17148fb00f918cd'
TIANMA_SHA256 = '24aea6aef2970b641ec716522cebdc81500594cb53574b6c3587b2f061913084'
FIRMWARE_BYTES = 245760
FIRMWARE_URL = ('https://raw.githubusercontent.com/map220v/nt36532e_win/'
                '603b0d2a8303ca95983bcf93be396a8c1a950d07/firmware/novatek_nt36532e_fw.bin')
IMAGE_SHA256 = 'db456a23fae86cceae798b13a9fa7242eb8315fb763fe76cc78262e4778d3ab6'
KERNEL_SHA256 = 'e0276631babf2eaa71e844358596f6aeb9f048b62fbad0201759e8bd8282dbd1'
FIRMWARE_OFFSET = 1887652


def validate(data, expected=TIANMA_SHA256):
    if len(data) != FIRMWARE_BYTES or hashlib.sha256(data).hexdigest() != expected:
        raise ValueError('Novatek firmware differs from the pinned Tianma input')
    return data


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', type=Path)
    parser.add_argument('--image', type=Path,
                        help='Verified v3 boot image from which to recover the build input')
    parser.add_argument('--verify-tianma', action='store_true',
                        help='Validate an already staged Tianma firmware file')
    args = parser.parse_args()
    if args.verify_tianma:
        validate(args.target.read_bytes())
    elif args.image is None:
        with urlopen(FIRMWARE_URL, timeout=20) as source:
            data = validate(source.read(FIRMWARE_BYTES + 1), FIRMWARE_SHA256)
        args.target.parent.mkdir(parents=True, exist_ok=True)
        args.target.write_bytes(data)
    else:
        image = args.image.read_bytes()
        if hashlib.sha256(image).hexdigest() != IMAGE_SHA256:
            parser.error('Expected the pinned lock-screen-tested v3 image')
        package = runpy.run_path(str(Path(__file__).with_name('package-gm171-m6e.py')))
        with tempfile.TemporaryDirectory() as temporary:
            payload = Path(temporary) / 'payload.img'
            payload.write_bytes(package['split_boot'](image)['payload'])
            fat = package['load']('prepare-m5-entry-probe.py')['Fat32'](payload)
            kernel = fat.read_file(package['KERNEL'])
        if hashlib.sha256(kernel).hexdigest() != KERNEL_SHA256:
            parser.error('Unexpected v3 kernel')
        data = validate(kernel[FIRMWARE_OFFSET:FIRMWARE_OFFSET + FIRMWARE_BYTES])
        if args.target.exists() and args.target.read_bytes() != data:
            parser.error('Target already contains a different firmware input')
        args.target.parent.mkdir(parents=True, exist_ok=True)
        args.target.write_bytes(data)
    expected = TIANMA_SHA256 if args.image or args.verify_tianma else FIRMWARE_SHA256
    print(f'PASS: touch firmware {FIRMWARE_BYTES} bytes SHA-256 {expected}')
