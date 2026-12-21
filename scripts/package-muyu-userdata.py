"""Package the existing GM171 v3 loader with fresh 8 GiB persistent Data."""

import argparse
import hashlib
import json
from pathlib import Path
import runpy
import struct
import tempfile
import tomllib
import uuid


SCRIPTS = Path(__file__).resolve().parent
TEMPLATE_SHA = 'db456a23fae86cceae798b13a9fa7242eb8315fb763fe76cc78262e4778d3ab6'
DATA_UUID = '58b481f8-4243-4430-bf60-ddd1638d4c6e'
BLOCK = 4096


def sha(data):
    return hashlib.sha256(data).hexdigest()


def check_seed(data, provenance, validator):
    record = validator['validate_packed_ramdisk'](data)
    if (record['logical_bytes'] != 8 << 30
            or provenance['logical_bytes'] != 8 << 30
            or provenance['packed_sha256'] != record['sha256']
            or provenance['volume_uuid'].lower() != DATA_UUID
            or provenance['os_profile'] != 'ipados-27.0.1-24A446'
            or provenance['skip_setup'] is not False):
        raise ValueError('Expected a verified fresh 24A446 8 GiB Data seed')
    inspector = runpy.run_path(str(SCRIPTS / 'inspect-apfs-image.py'))
    cursor = 32 + record['extents'] * 16
    volumes = {}
    container = None
    for index in range(record['extents']):
        offset, size = struct.unpack_from('<QQ', data, 32 + index * 16)
        extent = data[cursor:cursor + size]
        cursor += size
        if offset == 0:
            container = extent[:BLOCK]
        for start in range(0, size, BLOCK):
            block = extent[start:start + BLOCK]
            if block[32:36] != b'APSB' or not inspector['fletcher64'](block):
                continue
            oid, xid = struct.unpack_from('<QQ', block, 8)
            if oid not in volumes or xid > volumes[oid][0]:
                volumes[oid] = (xid, str(uuid.UUID(bytes=block[240:256])))
    if (container is None or container[32:36] != b'NXSB'
            or not inspector['fletcher64'](container)
            or struct.unpack_from('<I', container, 36)[0] != BLOCK
            or struct.unpack_from('<Q', container, 40)[0] * BLOCK != 8 << 30):
        raise ValueError('APFS container does not contain exactly 8 GiB')
    if DATA_UUID not in {value[1] for value in volumes.values()}:
        raise ValueError('The packed APFS Data UUID does not match the kernel')
    record['container_uuid'] = str(uuid.UUID(bytes=container[72:88]))
    record['volume_uuid'] = DATA_UUID
    record['apfs_container_bytes'] = 8 << 30
    return record


def persistent_adt(data, validator):
    root, end = validator['parse_node'](data, 0, 0, '')
    if end != len(data):
        raise ValueError('Trailing ADT bytes')
    chosen, = [node for node in root.children if node.name == 'chosen']

    def encode(node, persistent):
        properties = [prop for prop in node.properties
                      if not (persistent and node is chosen and prop.name == 'ephemeral-storage')]
        result = bytearray(struct.pack('<II', len(properties), len(node.children)))
        for prop in properties:
            result.extend(struct.pack('<32sI', prop.name.encode(), len(prop.value)))
            result.extend(prop.value)
            result.extend(bytes(-len(prop.value) % 4))
        for child in node.children:
            result.extend(encode(child, persistent))
        return bytes(result)

    if encode(root, False) != data:
        raise ValueError('ADT failed byte-for-byte round-trip')
    updated = encode(root, True)
    checked, end = validator['parse_node'](updated, 0, 0, '')
    check_chosen, = [node for node in checked.children if node.name == 'chosen']
    if end != len(updated) or any(prop.name == 'ephemeral-storage'
                                  for prop in check_chosen.properties):
        raise ValueError('Persistent ADT failed readback')
    return updated


def persistent_menu(raw, install):
    menu = tomllib.loads(raw.decode())
    original = json.loads(json.dumps(menu))
    for entry in menu['entry']:
        if entry['type'] != 'xnu':
            continue
        tokens = entry['args'].split()
        keys = [token.split('=', 1)[0] for token in tokens]
        if len(keys) != len(set(keys)):
            raise ValueError('Ambiguous source menu arguments')
        tokens = [token for token in tokens if token.split('=', 1)[0]
                  not in ('muyu-root-partition', 'sheng-data-persist', 'data-reset')]
        tokens.append('sheng-data-persist=2')
        if install:
            tokens.append('data-reset=1')
        entry['args'] = ' '.join(tokens)
        if len(entry['args'].encode()) > 1000:
            raise ValueError('Boot arguments exceed 1000 bytes')
    text = raw.decode()
    for before, after in zip(original['entry'], menu['entry']):
        if before.get('args') != after.get('args'):
            text = text.replace('args = ' + json.dumps(before['args']),
                                'args = ' + json.dumps(after['args']), 1)
    if tomllib.loads(text) != menu:
        raise ValueError('Menu failed structured readback')
    return text.encode(), menu


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--template', type=Path, required=True)
    parser.add_argument('--seed', type=Path, required=True)
    parser.add_argument('--provenance', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Output directory already exists')
    template = args.template.read_bytes()
    if sha(template) != TEMPLATE_SHA:
        raise ValueError('Expected the lockscreen-tested GM171 v3 template')
    package = runpy.run_path(str(SCRIPTS / 'package-gm171-m6e.py'))
    display = runpy.run_path(str(SCRIPTS / 'prepare-muyu-display-v0.py'))
    validator = runpy.run_path(str(SCRIPTS / 'verify-m5-adt.py'))
    fat_type = runpy.run_path(str(SCRIPTS / 'prepare-m5-entry-probe.py'))['Fat32']
    provenance = json.loads(args.provenance.read_text(encoding='utf-8'))
    seed = args.seed.read_bytes()
    seed_record = check_seed(seed, provenance, validator)
    print('Fresh 8 GiB seed verified', flush=True)
    parts = package['split_boot'](template)
    args.output.mkdir(parents=True)
    reports = {}
    with tempfile.TemporaryDirectory(prefix='gm171-persistent-', dir=args.output) as directory:
        temporary = Path(directory)
        source = temporary / 'source.img'
        source.write_bytes(parts['payload'])
        print('Reading template FAT inventory', flush=True)
        baseline = package['inventory'](fat_type(source))
        print('Template FAT inventory verified', flush=True)
        adt_name = package['KERNEL'] + '.adt'
        adt = persistent_adt(baseline[adt_name], validator)
        for install in (False, True):
            label = 'install-reset' if install else 'normal'
            files = dict(baseline)
            files[adt_name] = adt
            files[package['SEED']] = seed
            files[package['CONFIG']], menu = persistent_menu(baseline[package['CONFIG']], install)
            payload_path = temporary / (label + '.img')
            print('Formatting', label, flush=True)
            display['reformat'](payload_path, files, len(parts['payload']))
            if package['inventory'](fat_type(payload_path)) != files:
                raise ValueError('Payload files failed FAT readback')
            boot = args.output / ('gm171-v3-userdata-8g-' + label + '.img')
            report = display['compose'](template, parts['payload'], payload_path.read_bytes(), boot)
            checked = package['split_boot'](boot.read_bytes())
            if checked['field'] != parts['field']:
                raise ValueError('UEFI field changed during packaging')
            changed = {name for name in files if files[name] != baseline[name]}
            if not changed <= {adt_name, package['SEED'], package['CONFIG']}:
                raise ValueError('Unexpected payload change')
            report.update(template_sha256=TEMPLATE_SHA, root_partition='userdata',
                          data_persistence=2, data_reset=install, seed=seed_record,
                          uefi_byte_identical=True, device_tested=False,
                          template_device_result='lockscreen observed before storage changes',
                          kernel_sha256=sha(files[package['KERNEL']]),
                          changed_files=sorted(changed),
                          menu_arg_bytes={entry['id']: len(entry['args'].encode())
                                          for entry in menu['entry'] if entry['type'] == 'xnu'},
                          files={name: dict(bytes=len(data), sha256=sha(data))
                                 for name, data in files.items()})
            boot.with_suffix('.img.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
            reports[label] = report
            print(label, report['boot_sha256'], report['menu_arg_bytes'], flush=True)
        if {name for name in reports['normal']['files']
                if reports['normal']['files'][name] != reports['install-reset']['files'][name]} != {package['CONFIG']}:
            raise ValueError('Normal and install images differ outside the boot menu')
    (args.output / 'boot-report.json').write_text(json.dumps(reports, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
