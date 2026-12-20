#!/usr/bin/env python3
"""Adapt the GM171 GPU payload to Muyu's dedicated unixnu root and M6E loader."""

import argparse
import hashlib
import json
from pathlib import Path
import runpy
import struct
import tempfile
import tomllib
import zlib


SCRIPTS = Path(__file__).resolve().parent
BASE_SHA = '1e3fcbd02b5fad5fa88208a2b18817e3b0319edd9553cbe8755591d8970836c9'
GPU_SHA = '748bb0510c4b742db9cde54a05f3e455a09718e00e4728da0b8b6a01423b9a3f'
GMU_FD_SHA = '0d0fba4a8b26f5bb36905ca7222d5f8146fc067774ede79cd79867f583ccfbe6'
CONFIG = 'EFI/UniXNU/unixnu.toml'
KERNEL = 'EFI/UniXNU/Payloads/kernel.macho'
SEED = 'EFI/UniXNU/Payloads/scratch-data.img'
PAGE = 4096


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load(name):
    return runpy.run_path(str(SCRIPTS / name))


def align(value, boundary):
    return (value + boundary - 1) // boundary * boundary


def image_id(field, payload):
    digest = hashlib.sha1()
    for part in (field, payload, b''):
        digest.update(part)
        digest.update(struct.pack('<I', len(part)))
    return digest.digest()


def split_boot(data):
    if len(data) < PAGE or data[:8] != b'ANDROID!':
        raise ValueError('Expected an Android boot image')
    ksize, kaddr, rsize, raddr, second, saddr, tags, page, version, _ = struct.unpack_from('<10I', data, 8)
    if (kaddr, raddr, second, saddr, tags, page, version) != (
            0x8000, 0x1000000, 0, 0, 0x1e00000, PAGE, 0):
        raise ValueError('Unexpected Android v0 boot geometry')
    start = PAGE + align(ksize, PAGE)
    end = start + rsize
    if end > len(data) or any(data[end:]):
        raise ValueError('Truncated payload or nonzero trailing image data')
    field, payload = data[PAGE:PAGE + ksize], data[start:end]
    if data[576:596] != image_id(field, payload):
        raise ValueError('Android v0 image ID mismatch')
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
    expanded = inflater.decompress(field) + inflater.flush()
    if not inflater.eof or len(expanded) != 112 + 0x300000:
        raise ValueError('Unexpected BootShim/UEFI layout')
    if not inflater.unused_data.startswith(b'\xd0\x0d\xfe\xed'):
        raise ValueError('Missing appended device tree')
    return {'header': data[:PAGE], 'field': field, 'payload': payload,
            'shim': expanded[:112], 'fd': expanded[112:], 'tail': inflater.unused_data}


def inventory(fat):
    files = {}

    def walk(prefix, cluster):
        for name, entry in fat.entries(cluster).items():
            if name in ('.', '..') or entry['attributes'] & 0x08:
                continue
            path = f'{prefix}/{name}' if prefix else name
            if entry['attributes'] & 0x10:
                walk(path, entry['cluster'])
            else:
                files[path] = fat.read_file(path)

    walk('', fat.root_cluster)
    return files


def firmware_modules(fd):
    verifier = load('verify-firmware-fd.py')
    outer = verifier['parse_fv'](fd, 0, 'outer')
    expanded = verifier['decompress_fvmain'](fd, outer)
    offset = 8 if expanded[48:52] == b'_FVH' else 0
    inner = verifier['parse_fv'](expanded, offset, 'FVMAIN')
    modules = {}
    for item in inner['files']:
        blob = expanded[offset + item['offset']:offset + item['offset'] + item['size']]
        module = {'sha256': sha(blob)}
        for _, kind, section in verifier['sections'](blob, 24, len(blob)):
            if kind != 0x10:
                continue
            pe = section[4:]
            position = struct.unpack_from('<I', pe, 60)[0]
            if pe[position:position + 4] != b'PE\0\0':
                raise ValueError('Invalid PE signature in UEFI module')
            count = struct.unpack_from('<H', pe, position + 6)[0]
            optional = struct.unpack_from('<H', pe, position + 20)[0]
            table = position + 24 + optional
            module['sections'] = {}
            for index in range(count):
                start = table + index * 40
                name = pe[start:start + 8].rstrip(b'\0').decode('ascii')
                size, file_offset = struct.unpack_from('<II', pe, start + 16)
                module['sections'][name] = sha(pe[file_offset:file_offset + size])
        modules[item['guid'].lower()] = module
    return modules, verifier['REQUIRED_MODULES']


def baseline_loaders_with_gmu_firmware(baseline_fd, gmu_fd):
    verifier = load('verify-firmware-fd.py')
    outer = verifier['parse_fv'](baseline_fd, 0, 'baseline outer')
    expanded = verifier['decompress_fvmain'](baseline_fd, outer)
    baseline_compressed_fv = None
    for item in outer['files']:
        if item['type'] != 0x0b:
            continue
        blob = baseline_fd[item['offset']:item['offset'] + item['size']]
        candidates = list(verifier['sections'](blob, 24, len(blob)))
        if len(candidates) != 1 or candidates[0][1] != 2:
            continue
        section = candidates[0][2]
        if section[4:20] == verifier['LZMA_GUID'].bytes_le:
            if baseline_compressed_fv is not None:
                raise ValueError('Baseline has multiple compressed FV files')
            baseline_compressed_fv = section[24:]
    if baseline_compressed_fv is None:
        raise ValueError('Baseline has no supported compressed FVMAIN')

    donor = verifier['parse_fv'](gmu_fd, 0, 'GMU outer')
    parts = []
    replaced = False
    for item in donor['files']:
        start = item['offset']
        blob = gmu_fd[start:start + item['size']]
        if item['type'] == 0x0b:
            candidates = list(verifier['sections'](blob, 24, len(blob)))
            if len(candidates) != 1 or candidates[0][1] != 2 or replaced:
                raise ValueError('Unexpected compressed FV file layout')
            section = candidates[0][2]
            if section[4:20] != verifier['LZMA_GUID'].bytes_le:
                raise ValueError('Unexpected FV compression GUID')
            section_header = bytearray(section[:24])
            section_header[:3] = (24 + len(baseline_compressed_fv)).to_bytes(3, 'little')
            header = bytearray(blob[:24])
            header[20:23] = (48 + len(baseline_compressed_fv)).to_bytes(3, 'little')
            if header[19] & 0x40:
                raise ValueError('Unsupported checksummed compressed FV file')
            header[16] = header[17] = 0
            checksum_header = bytearray(header)
            checksum_header[23] = 0
            header[16] = (-sum(checksum_header)) & 0xff
            header[17] = 0xaa
            blob = bytes(header) + bytes(section_header) + baseline_compressed_fv
            replaced = True
        parts.append(blob)
    if not replaced:
        raise ValueError('GMU firmware has no compressed FVMAIN')
    first = donor['files'][0]['offset']
    result = bytearray(gmu_fd[:first])
    for blob in parts:
        result.extend(blob)
        result.extend(b'\xff' * (-len(result) % 8))
    if len(result) > len(gmu_fd):
        raise ValueError('M6E loader volume does not fit GMU firmware')
    result.extend(b'\xff' * (len(gmu_fd) - len(result)))
    result = bytes(result)
    checked_outer = verifier['parse_fv'](result, 0, 'combined outer')
    if verifier['decompress_fvmain'](result, checked_outer) != expanded:
        raise ValueError('Combined firmware did not preserve M6E FVMAIN')
    for old, new in zip(donor['files'], checked_outer['files'], strict=True):
        if old['type'] == 0x0b:
            continue
        if gmu_fd[old['offset']:old['offset'] + old['size']] != result[new['offset']:new['offset'] + new['size']]:
            raise ValueError('Combined firmware changed a GMU outer module')
    return bytes(result)


def adapt_menu(raw):
    menu = tomllib.loads(raw.decode('utf-8'))
    old = json.loads(json.dumps(menu))
    drop = {'sheng-data-persist', 'sheng-log', 'msgbuf', 'appsync'}
    for entry in menu['entry']:
        if entry['type'] != 'xnu':
            continue
        tokens = entry['args'].split()
        keys = [token.split('=', 1)[0] for token in tokens]
        if len(keys) != len(set(keys)):
            raise ValueError('Duplicate source boot arguments')
        if any(key in keys for key in ('muyu-root-partition', 'sheng-autoreset')):
            raise ValueError('Unexpected source root or autoreset argument')
        tokens = [token for token in tokens if token.split('=', 1)[0] not in drop]
        tokens += ['muyu-root-partition=unixnu', 'sheng-data-persist=0', 'sheng-log=0']
        entry['args'] = ' '.join(tokens)
        if len(entry['args'].encode()) > 1000:
            raise ValueError('DarwinBoot arguments exceed 1000 bytes')
        if not {'sheng-gpu-owned-coherent=1', 'sheng-gpu-metal=2',
                'sheng-gpu-addon=1', 'sheng-gpu-power=9'} <= set(tokens):
            raise ValueError('Required GPU arguments missing')
    updated = raw
    for before, after in zip(old['entry'], menu['entry'], strict=True):
        if before.get('args') == after.get('args'):
            continue
        assignment = ('args = ' + json.dumps(before['args'])).encode()
        if updated.count(assignment) != 1:
            raise ValueError('Ambiguous menu argument assignment')
        updated = updated.replace(assignment, ('args = ' + json.dumps(after['args'])).encode(), 1)
    if tomllib.loads(updated.decode()) != menu:
        raise ValueError('Menu failed to round-trip')
    return updated, menu


def adapt_adt(base_data, gpu_data):
    adt = load('verify-m5-adt.py')
    base, end = adt['parse_node'](base_data, 0, 0, '')
    if end != len(base_data):
        raise ValueError('Trailing baseline ADT bytes')
    gpu, end = adt['parse_node'](gpu_data, 0, 0, '')
    if end != len(gpu_data):
        raise ValueError('Trailing GPU ADT bytes')
    base_chosen, = [node for node in base.children if node.name == 'chosen']
    gpu_chosen, = [node for node in gpu.children if node.name == 'chosen']
    memory_map, = [node for node in base_chosen.children if node.name == 'memory-map']
    required = ('boot-manifest-hash', 'owner-boot-manifest-domain', 'root-matching', 'unique-chip-id')
    for name in required:
        if adt['require_property'](base_chosen, name) != adt['require_property'](gpu_chosen, name):
            raise ValueError(f'GPU kernel payload identity differs from baseline: {name}')
    gmu, = [node for node in gpu.children if node.name == 'gmu-memory']
    if adt['require_property'](gmu, 'reg') != struct.pack('<QQ', 0xc8000000, 0x2000000):
        raise ValueError('Unexpected GMU pool')
    if any(node.name == 'gmu-memory' for node in base.children):
        raise ValueError('Baseline already contains a GMU pool')
    fixups = adt['require_property'](gpu_chosen, 'text-fixups')
    if any(prop.name == 'text-fixups' for prop in base_chosen.properties):
        raise ValueError('Baseline already contains text fixups')
    if any(prop.name == 'GpuAddon' for prop in memory_map.properties):
        raise ValueError('Baseline already contains a GPU addon')

    def encode(node, modify=False):
        properties = [(item.name, item.value) for item in node.properties]
        children = list(node.children)
        if modify and node is base_chosen:
            properties.append(('text-fixups', fixups))
        if modify and node is memory_map:
            properties.append(('GpuAddon', bytes(16)))
        if modify and node is base:
            children.append(gmu)
        output = bytearray(struct.pack('<II', len(properties), len(children)))
        for name, value in properties:
            output.extend(struct.pack('<32sI', name.encode(), len(value)))
            output.extend(value + bytes(-len(value) % 4))
        for child in children:
            output.extend(encode(child, modify))
        return bytes(output)

    if encode(base) != base_data:
        raise ValueError('Baseline ADT failed to round-trip')
    result = encode(base, True)
    check, end = adt['parse_node'](result, 0, 0, '')
    if end != len(result):
        raise ValueError('Adapted ADT failed to round-trip')
    return result, {node.path: {prop.name: sha(prop.value) for prop in node.properties}
                    for node in adt['walk_nodes'](check)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--gpu-image', type=Path, required=True)
    parser.add_argument('--gmu-uefi-image', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or args.output.with_suffix('.img.json').exists():
        parser.error('output already exists')
    baseline_raw, gpu_raw = args.baseline.read_bytes(), args.gpu_image.read_bytes()
    if (sha(baseline_raw), sha(gpu_raw)) != (BASE_SHA, GPU_SHA):
        raise ValueError('Baseline or GPU source image differs from its pinned SHA-256')
    baseline, gpu = split_boot(baseline_raw), split_boot(gpu_raw)
    firmware = split_boot(args.gmu_uefi_image.read_bytes())
    if sha(firmware['fd']) != GMU_FD_SHA:
        raise ValueError('Expected the M6E-derived GMU-reserving UEFI build')
    for name in ('shim', 'tail', 'payload'):
        if firmware[name] != baseline[name]:
            raise ValueError(f'GMU firmware donor differs outside the FD: {name}')
    donor_fd_sha = sha(firmware['fd'])
    firmware['fd'] = baseline_loaders_with_gmu_firmware(baseline['fd'], firmware['fd'])
    compressor = zlib.compressobj(9, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
    firmware['field'] = compressor.compress(firmware['shim'] + firmware['fd']) + compressor.flush() + firmware['tail']
    old_modules, required = firmware_modules(baseline['fd'])
    new_modules, _ = firmware_modules(firmware['fd'])
    for name in ('DarwinBoot', 'UniXNU', 'UniXNUDxe', 'UniXNURamDiskDxe'):
        guid = str(required[name]).lower()
        if old_modules.get(guid) != new_modules.get(guid):
            raise ValueError(f'Combined firmware changed baseline loader module: {name}')

    fat_type = load('prepare-m5-entry-probe.py')['Fat32']
    reformat = load('prepare-muyu-display-v0.py')['reformat']
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        source_payloads = []
        for label, parts in (('baseline', baseline), ('gpu', gpu)):
            path = folder / f'{label}.img'
            path.write_bytes(parts['payload'])
            source_payloads.append(inventory(fat_type(path)))
        base_files, gpu_files = source_payloads
        expected = {CONFIG, KERNEL, KERNEL + '.adt', KERNEL + '.crypto-hmac.json',
                    KERNEL + '.trustcache', KERNEL + '.vroot', SEED}
        if set(base_files) != expected or set(gpu_files) != expected | {KERNEL + '.gpuaddon'}:
            raise ValueError('Unexpected source FAT file inventory')
        if base_files[KERNEL + '.vroot'] != gpu_files[KERNEL + '.vroot']:
            raise ValueError('Root policy sidecars differ')
        integrity = json.loads(gpu_files[KERNEL + '.crypto-hmac.json'])
        if integrity['kernel_sha256'] != sha(gpu_files[KERNEL]):
            raise ValueError('Source GPU kernel hash does not match its integrity record')
        files = dict(gpu_files)
        files[CONFIG], menu = adapt_menu(files[CONFIG])
        files[KERNEL + '.adt'], adt_properties = adapt_adt(base_files[KERNEL + '.adt'], files[KERNEL + '.adt'])
        files[SEED] = base_files[SEED]
        validator = load('verify-m5-adt.py')
        seed = validator['validate_packed_ramdisk'](files[SEED])
        trust = validator['validate_trust_cache'](files[KERNEL + '.trustcache'])
        payload_path = folder / 'candidate.img'
        reformat(payload_path, files, len(gpu['payload']))
        readback = inventory(fat_type(payload_path))
        if readback != files:
            raise ValueError('FAT readback differs from packaged files')
        payload = payload_path.read_bytes()

    field = firmware['field']
    header = bytearray(baseline['header'])
    struct.pack_into('<I', header, 8, len(field))
    struct.pack_into('<I', header, 16, len(payload))
    header[576:596] = image_id(field, payload)
    output = bytes(header) + field + bytes(-len(field) % PAGE) + payload
    checked = split_boot(output)
    if checked['payload'] != payload or checked['fd'] != firmware['fd']:
        raise ValueError('Final image failed readback')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('xb') as stream:
        stream.write(output)
    report = {
        'baseline_sha256': sha(baseline_raw), 'gpu_source_sha256': sha(gpu_raw),
        'boot_sha256': sha(output), 'boot_bytes': len(output),
        'uefi_fd_sha256': sha(checked['fd']),
        'gmu_outer_firmware_donor_sha256': donor_fd_sha,
        'baseline_fvmain_byte_identical': True,
        'baseline_loader_code_sections_match': all(
            old_modules[str(required[name]).lower()].get('sections', {}).get('.text') ==
            new_modules[str(required[name]).lower()].get('sections', {}).get('.text')
            for name in ('DarwinBoot', 'UniXNU', 'UniXNUDxe', 'UniXNURamDiskDxe')),
        'loader_modules': {name: {'baseline': old_modules[str(required[name]).lower()],
                                  'gmu_build': new_modules[str(required[name]).lower()]}
                           for name in ('DarwinBoot', 'UniXNU', 'UniXNUDxe', 'UniXNURamDiskDxe')},
        'kernel_sha256': sha(files[KERNEL]), 'kernel_bytes_unchanged_from_gpu_image': True,
        'root_partition': 'unixnu', 'data_persistence': 0, 'storage_logging': 0,
        'apps_sync_enabled': False, 'seed': seed, 'trust': trust,
        'menu_arg_bytes': {entry['id']: len(entry['args'].encode())
                           for entry in menu['entry'] if entry['type'] == 'xnu'},
        'files': {name: {'bytes': len(data), 'sha256': sha(data)} for name, data in files.items()},
        'adt_properties_sha256': adt_properties,
        'status': 'offline-pass', 'device_tested': False,
    }
    args.output.with_suffix('.img.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items()
                      if key not in ('files', 'adt_properties_sha256', 'loader_modules')}, indent=2))


if __name__ == '__main__':
    main()
