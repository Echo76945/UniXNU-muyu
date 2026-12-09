"""Pinned panel firmware used by the previously tested Muyu bring-up path."""
import hashlib
from pathlib import Path
from urllib.request import urlopen
import sys

FIRMWARE_SHA256 = '358d7115e8be27926d57aaffbf2d0313edb810cc6b532869d17148fb00f918cd'
FIRMWARE_BYTES = 245760
FIRMWARE_URL = ('https://raw.githubusercontent.com/map220v/nt36532e_win/'
                '603b0d2a8303ca95983bcf93be396a8c1a950d07/firmware/novatek_nt36532e_fw.bin')

if __name__ == '__main__':
    target = Path(sys.argv[1])
    with urlopen(FIRMWARE_URL, timeout=20) as source:
        data = source.read(FIRMWARE_BYTES + 1)
    if len(data) != FIRMWARE_BYTES or hashlib.sha256(data).hexdigest() != FIRMWARE_SHA256:
        raise SystemExit('Novatek firmware differs from the reviewed input')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
