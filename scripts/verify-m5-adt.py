#!/usr/bin/env python3
"""Verify the M5 ADT handoff against DarwinBoot's on-device checks."""
import argparse
from dataclasses import dataclass
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import tomllib


ROOT = Path(__file__).resolve().parents[1]
MIN_WINDOW = 0x10000000
MAX_WINDOW = 0x200000000
MAX_RAMDISK_INPUT = 0x10000000
MAX_RAMDISK_LOGICAL = 1 << 40
WINDOW_ALIGN = 0x200000
PAGE_SIZE = 0x1000
WINDOW_RESERVE_MIN = 0x2000000


def load_script(name):
    path = ROOT / 'scripts' / name
    spec = importlib.util.spec_from_file_location(path.stem.replace('-', '_'), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def align(value, boundary):
    return (value + boundary - 1) // boundary * boundary


@dataclass
class Property:
    name: str
    value: bytes
    offset: int


@dataclass
class Node:
    name: str | None
    path: str
    properties: list[Property]
    children: list['Node']
    offset: int


def read_property_name(raw):
    terminator = raw.find(b'\0')
    if terminator < 0:
        raise SystemExit(f'ADT property name lacks a terminator at {raw!r}')
    try:
        return raw[:terminator].decode('ascii')
    except UnicodeDecodeError as error:
        raise SystemExit(f'ADT property name is not ASCII: {error}') from error


def parse_node(data, offset, depth, parent_path):
    if depth > 64 or len(data) - offset < 8:
        raise SystemExit(f'ADT node header is invalid at {offset:#x}')
    node_offset = offset
    property_count, child_count = struct.unpack_from('<II', data, offset)
    offset += 8
    if property_count > (len(data) - offset) // 36:
        raise SystemExit(f'ADT property count is impossible at {offset - 8:#x}')

    properties = []
    for _ in range(property_count):
        if len(data) - offset < 36:
            raise SystemExit(f'ADT property header is truncated at {offset:#x}')
        name = read_property_name(data[offset:offset + 32])
        length = struct.unpack_from('<I', data, offset + 32)[0]
        value_offset = offset + 36
        if length > len(data) - value_offset:
            raise SystemExit(f'ADT property {name!r} is truncated at {value_offset:#x}')
        properties.append(Property(name, data[value_offset:value_offset + length], value_offset))
        offset = align(value_offset + length, 4)
        if offset > len(data):
            raise SystemExit(f'ADT property {name!r} alignment leaves the tree')

    names = [item.name for item in properties if item.name == 'name']
    if len(names) > 1:
        raise SystemExit(f'ADT node at depth {depth} has duplicate name properties')
    name = None
    if names:
        raw_name = next(item.value for item in properties if item.name == 'name')
        name = raw_name.split(b'\0', 1)[0].decode('ascii')
    path = (parent_path.rstrip('/') + '/' + name) if name else parent_path + '/?'

    seen = set()
    for item in properties:
        if item.name in seen:
            raise SystemExit(f'ADT node {path} has duplicate property {item.name!r}')
        seen.add(item.name)

    if child_count > (len(data) - offset) // 8:
        raise SystemExit(f'ADT child count is impossible at {offset:#x}')
    children = []
    for _ in range(child_count):
        child, offset = parse_node(data, offset, depth + 1, path)
        children.append(child)
    return Node(name, path, properties, children, node_offset), offset


def walk_nodes(root):
    yield root
    for child in root.children:
        yield from walk_nodes(child)


def validate_trust_cache(data):
    if len(data) < 8:
        raise SystemExit('Trust cache is shorter than its module table')
    count = struct.unpack_from('<I', data)[0]
    if count == 0 or count > 128 or count > (len(data) - 4) // 4:
        raise SystemExit(f'Trust cache module count is invalid: {count}')
    modules = []
    for index in range(count):
        start = struct.unpack_from('<I', data, 4 + index * 4)[0]
        end = struct.unpack_from('<I', data, 8 + index * 4)[0] if index + 1 < count else len(data)
        if start < 4 + count * 4 or start & 3 or end > len(data) or end < start or end - start < 24:
            raise SystemExit(f'Trust cache module {index} range is invalid')
        if struct.unpack_from('<I', data, start)[0] != 2:
            raise SystemExit(f'Trust cache module {index} has an unsupported version')
        entries = struct.unpack_from('<I', data, start + 20)[0]
        if entries > (end - start - 24) // 24 or end - start != 24 + entries * 24:
            raise SystemExit(f'Trust cache module {index} entry table is invalid')
        for entry in range(entries):
            digest = data[start + 24 + entry * 24:start + 44 + entry * 24]
            digest_type = data[start + 44 + entry * 24]
            if digest_type < 1 or digest_type > 4:
                raise SystemExit(f'Trust cache module {index} entry {entry} has an invalid digest type')
            if entry and data[start + entry * 24:start + 20 + entry * 24] >= digest:
                raise SystemExit(f'Trust cache module {index} entries are not strictly sorted')
        modules.append({'start': start, 'bytes': end - start, 'entries': entries})
    return {'modules': modules, 'bytes': len(data), 'sha256': sha256(data)}


def validate_packed_ramdisk(data):
    if len(data) < 32 or data[:8] != b'DBRDISK1':
        raise SystemExit('Data seed does not have the DBRDISK1 header')
    version, page_size = struct.unpack_from('<II', data, 8)
    logical_size, count = struct.unpack_from('<QQ', data, 16)
    if version != 1 or page_size != PAGE_SIZE:
        raise SystemExit(f'Data seed format is v{version}/{page_size}, expected v1/{PAGE_SIZE}')
    if logical_size == 0 or logical_size > MAX_RAMDISK_LOGICAL or logical_size & (PAGE_SIZE - 1):
        raise SystemExit(f'Data seed logical size is invalid: {logical_size:#x}')
    if count > 65536 or count > (len(data) - 32) // 16:
        raise SystemExit(f'Data seed extent count is invalid: {count}')
    cursor = 32 + count * 16
    end = 0
    for index in range(count):
        offset, length = struct.unpack_from('<QQ', data, 32 + index * 16)
        if not length or (offset | length) & (PAGE_SIZE - 1):
            raise SystemExit(f'Data seed extent {index} is empty or unaligned')
        if offset < end or offset > logical_size or length > logical_size - offset:
            raise SystemExit(f'Data seed extent {index} is unsorted or outside the logical disk')
        if length > len(data) - cursor:
            raise SystemExit(f'Data seed extent {index} exceeds the packed file')
        end = offset + length
        cursor += length
    if cursor != len(data):
        raise SystemExit(f'Data seed has {len(data) - cursor} unclaimed packed bytes')
    return {
        'format': 'DBRDISK1',
        'logical_bytes': logical_size,
        'extents': count,
        'packed_bytes': len(data),
        'sha256': sha256(data),
    }


def kernel_span(kernel):
    magic, _, _, _, command_count, command_bytes = struct.unpack_from('<IiiIII', kernel)
    if magic != 0xFEEDFACF:
        raise SystemExit('Kernel is not a 64-bit Mach-O')
    if command_bytes > len(kernel) - 32:
        raise SystemExit('Kernel load-command table exceeds the file')
    offset = 32
    segments = []
    entry = None
    for _ in range(command_count):
        if len(kernel) - offset < 8:
            raise SystemExit('Kernel load command is truncated')
        command, length = struct.unpack_from('<II', kernel, offset)
        if length < 8 or length & 7 or length > len(kernel) - offset:
            raise SystemExit('Kernel load command length is invalid')
        if command == 0x19 and length >= 72:
            address, size, file_offset, file_size = struct.unpack_from('<QQQQ', kernel, offset + 24)
            if size:
                if file_offset > len(kernel) or file_size > len(kernel) - file_offset:
                    raise SystemExit('Kernel segment exceeds the file')
                segments.append((address, size, file_offset, file_size))
        elif command == 5 and length == 288:
            entry = struct.unpack_from('<Q', kernel, offset + 272)[0]
        offset += length
    if offset != 32 + command_bytes or entry is None or not segments:
        raise SystemExit('Kernel load-command table is incomplete')
    base = min(item[0] for item in segments)
    end = max(item[0] + item[1] for item in segments)
    return {'base': base, 'end': end, 'span': end - base, 'entry': entry}


def require_property(node, name, length=None):
    matches = [item for item in node.properties if item.name == name]
    if len(matches) != 1:
        raise SystemExit(f'{node.path} must contain exactly one {name!r} property')
    value = matches[0].value
    if length is not None and len(value) != length:
        raise SystemExit(f'{node.path}/{name} is {len(value)} bytes, expected {length}')
    return value


def optional_zero_table(node, name, minimum=16):
    matches = [item for item in node.properties if item.name == name]
    if not matches:
        return None
    if len(matches) != 1:
        raise SystemExit(f'{node.path} has duplicate {name!r} properties')
    value = matches[0].value
    if len(value) < minimum or len(value) & 15 or any(value):
        raise SystemExit(f'{node.path}/{name} is not an empty aligned range table')
    return len(value) // 16


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--payload', required=True, type=Path)
    parser.add_argument('--default-console', action='store_true',
                        help='Require the opt-in userland console as the default boot entry')
    parser.add_argument('--display-trace', action='store_true',
                        help='Require display tracing only in the console entry')
    parser.add_argument('--logo-status', action='store_true', help='Require stalled-frame status on the console entry')
    focus = parser.add_mutually_exclusive_group()
    focus.add_argument('--launchservices-trace', action='store_true',
                        help='Sample lsd and SpringBoard together in the diagnostic entry')
    focus.add_argument('--logo-ui-history', action='store_true',
                       help='Require the startup graphics history in the diagnostic entry')
    parser.add_argument('--isolate-liveactivities', action='store_true',
                        help='Require the single liveactivitiesd override in the UI history entry')
    input_test = parser.add_mutually_exclusive_group()
    input_test.add_argument('--buttons', action='store_true', help='Require the physical-button diagnostic entry')
    input_test.add_argument('--touch', action='store_true', help='Require the Novatek touch diagnostic entry')
    parser.add_argument('--vnode-budget', action='store_true',
                        help='Require the vnode budget declared in board.toml')
    args = parser.parse_args()
    if args.logo_status and not args.display_trace:
        parser.error('--logo-status requires --display-trace')
    if args.launchservices_trace and not (args.logo_status and args.default_console):
        parser.error('--launchservices-trace requires --logo-status and --default-console')
    if args.logo_ui_history and not (args.logo_status and args.default_console):
        parser.error('--logo-ui-history requires --logo-status and --default-console')
    if args.isolate_liveactivities and not args.logo_ui_history:
        parser.error('--isolate-liveactivities requires --logo-ui-history')
    if args.buttons and not args.isolate_liveactivities:
        parser.error('--buttons requires --isolate-liveactivities')
    if args.touch and not args.isolate_liveactivities:
        parser.error('--touch requires --isolate-liveactivities')

    prepare = load_script('prepare-m5-entry-probe.py')
    fat = prepare.Fat32(args.payload)
    prefix = 'EFI/UniXNU/'
    adt = fat.read_file(prefix + 'Payloads/kernel.macho.adt')
    kernel = fat.read_file(prefix + 'Payloads/kernel.macho')
    trust_cache = fat.read_file(prefix + 'Payloads/kernel.macho.trustcache')
    data_seed = fat.read_file(prefix + 'Payloads/scratch-data.img')
    root_policies = fat.read_file(prefix + 'Payloads/kernel.macho.vroot')
    config = tomllib.loads(fat.read_file(prefix + 'unixnu.toml').decode('utf-8'))

    root, end = parse_node(adt, 0, 0, '')
    if end != len(adt):
        raise SystemExit(f'ADT has {len(adt) - end} trailing bytes')
    if root.path != '/device-tree':
        raise SystemExit(f'ADT root is {root.path!r}, expected /device-tree')

    nodes = {node.path: node for node in walk_nodes(root)}
    vnode_budget = None
    if args.vnode_budget:
        board = tomllib.loads((ROOT / 'board.toml').read_text(encoding='utf-8'))
        expected = board['adt']['defaults']['u32']['kern.maxvnodes']
        defaults = nodes.get('/device-tree/defaults')
        if defaults is None:
            raise SystemExit('ADT lacks /defaults')
        vnode_budget, = struct.unpack('<I', require_property(defaults, 'kern.maxvnodes', 4))
        if vnode_budget != expected:
            raise SystemExit(f'ADT vnode budget is {vnode_budget}, expected {expected}')
    chosen_path = '/device-tree/chosen'
    memory_map_path = chosen_path + '/memory-map'
    if chosen_path not in nodes or memory_map_path not in nodes:
        raise SystemExit('ADT lacks /chosen/memory-map')
    chosen = nodes[chosen_path]
    memory_map = nodes[memory_map_path]

    window_raw = require_property(chosen, 'darwinboot-memory-size', 8)
    window_size = struct.unpack('<Q', window_raw)[0]
    if not MIN_WINDOW <= window_size <= MAX_WINDOW or window_size % WINDOW_ALIGN:
        raise SystemExit(f'DarwinBoot window size is invalid: {window_size:#x}')

    excluded_slots = optional_zero_table(chosen, 'darwinboot-memory-excluded')
    inputs = [item for item in chosen.properties if item.name == 'darwinboot-loader-inputs']
    if inputs and (len(inputs) != 1 or len(inputs[0].value) != 64 or any(inputs[0].value)):
        raise SystemExit('/chosen/darwinboot-loader-inputs is not two empty 32-byte records')

    ramdisks = [item for item in memory_map.properties if item.name in ('RAMDisk', 'PackedRAMDisk')]
    if len(ramdisks) != 1 or len(ramdisks[0].value) != 16 or any(ramdisks[0].value):
        raise SystemExit('/chosen/memory-map must have one empty RAMDisk placeholder')
    ramdisk_property = ramdisks[0].name
    trust_raw = require_property(memory_map, 'TrustCache', 16)
    policies_raw = require_property(memory_map, 'RootPolicies', 16)
    if any(trust_raw) or any(policies_raw):
        raise SystemExit('TrustCache or RootPolicies placeholder is not zeroed')

    packed = validate_packed_ramdisk(data_seed)
    if ramdisk_property != 'PackedRAMDisk':
        raise SystemExit('The DBRDISK1 seed must use the PackedRAMDisk property')
    trust = validate_trust_cache(trust_cache)

    if len(root_policies) < 32 or root_policies[:8] != b'VROOTB01':
        raise SystemExit('RootPolicies sidecar has no VROOTB01 header')
    policy_version, policy_count, policy_size = struct.unpack_from('<QQQ', root_policies, 8)
    if policy_version != 1 or not 1 <= policy_count <= 16 or policy_size != len(root_policies):
        raise SystemExit('RootPolicies sidecar header is invalid')

    entries = config.get('entry', [])
    xnu = next((entry for entry in entries if entry.get('id') == 'xnu'), None)
    if xnu is None or xnu.get('type') != 'xnu':
        raise SystemExit('unixnu.toml has no xnu entry')
    if xnu.get('path') != 'Payloads/kernel.macho':
        raise SystemExit(f'unixnu.toml kernel path is {xnu.get("path")!r}')
    if xnu.get('initrd') != 'Payloads/scratch-data.img':
        raise SystemExit(f'unixnu.toml initrd is {xnu.get("initrd")!r}')
    boot = config.get('boot', {})
    expected_default = 'xnu-console' if args.default_console else 'xnu'
    if boot.get('default') != expected_default:
        raise SystemExit(f'unixnu.toml does not default to {expected_default}')
    if args.default_console or args.display_trace:
        consoles = [entry for entry in entries if entry.get('id') == 'xnu-console']
        console_args = ['-v', '-bravearktextconsole', 'muyu-panic-console=1']
        timeout = 5 if args.default_console else -1
        if args.display_trace:
            console_args.append('muyu-display-trace=1')
            if args.logo_status:
                console_args.append('muyu-logo-status=1')
            if args.launchservices_trace:
                console_args.append('boot-ui-focus=lsd')
            if args.logo_ui_history:
                console_args.append('muyu-logo-ui-history=1')
            liveactivities_override = 'sheng-disable-jobs=com.apple.liveactivitiesd'
            if args.isolate_liveactivities:
                if any(arg.startswith('sheng-disable-jobs=') for arg in xnu.get('args', '').split()):
                    raise SystemExit('Unexpected custom job override in the graphics entry')
                console_args.append(liveactivities_override)
            if args.buttons:
                if b'muyu-buttons\0' not in kernel:
                    raise SystemExit('Payload lacks the physical-button driver')
                console_args.append('muyu-buttons=1')
            if args.touch:
                if b'muyu-touch-drv\0' not in kernel:
                    raise SystemExit('Payload lacks the Novatek touch driver')
                if any(arg.startswith(('muyu-touch-', 'muyu-buttons=')) for arg in xnu.get('args', '').split()):
                    raise SystemExit('Unexpected input settings in the graphics entry')
                console_args.append('muyu-touch-drv=1')
            timeout = 0 if args.default_console else -1
            diagnostic_only = (*console_args, 'muyu-logo-status=1', 'boot-ui-focus=lsd',
                               'muyu-logo-ui-history=1', liveactivities_override)
            if any(arg in xnu.get('args', '').split() for arg in diagnostic_only):
                raise SystemExit('Diagnostic arguments leaked into the graphics entry')
        if (boot.get('timeout') != timeout or len(consoles) != 1
                or any(consoles[0].get(key) != xnu[key] for key in ('type', 'path', 'initrd'))
                or consoles[0].get('args', '').split() != xnu.get('args', '').split() + console_args):
            raise SystemExit('Unexpected default console configuration')

    span = kernel_span(kernel)
    if span['span'] > window_size or span['base'] & (PAGE_SIZE - 1):
        raise SystemExit('Kernel span does not fit the DarwinBoot window')
    ramdisk_bytes = align(packed['packed_bytes'], PAGE_SIZE)
    image_args = align(span['span'], 0x4000)
    image_tree = image_args + PAGE_SIZE
    image_ramdisk = align(image_tree + len(adt), PAGE_SIZE)
    image_trust = image_ramdisk + ramdisk_bytes
    image_addon = align(image_trust + len(trust_cache), 0x4000)
    image_policy = align(image_addon, 0x4000)
    image_used = align(image_policy + len(root_policies), 0x4000)
    if image_used > window_size - WINDOW_ALIGN:
        raise SystemExit('The placed payload exceeds the DarwinBoot window')

    report = {
        'schema': 1,
        'status': 'pass',
        'payload': {'path': str(args.payload), 'bytes': args.payload.stat().st_size, 'sha256': sha256(args.payload.read_bytes())},
        'adt': {
            'bytes': len(adt),
            'sha256': sha256(adt),
            'nodes': len(nodes),
            'root': root.path,
            'loader_inputs_present': bool(inputs),
            'excluded_slots_present': excluded_slots,
        },
        'handoff': {
            'ramdisk_property': ramdisk_property,
            'ramdisk_placeholder_zeroed': True,
            'trustcache_placeholder_zeroed': True,
            'root_policies_placeholder_zeroed': True,
            'window_bytes': window_size,
            'window_is_contiguous': excluded_slots is None,
            'image_used_estimate': image_used,
            'window_check_headroom': window_size - WINDOW_ALIGN - image_used,
        },
        'kernel': {
            'bytes': len(kernel),
            'sha256': sha256(kernel),
            'base': f"{span['base']:#x}",
            'entry': f"{span['entry']:#x}",
            'span': span['span'],
        },
        'data_seed': packed,
        'trust_cache': trust,
        'root_policies': {
            'bytes': len(root_policies),
            'sha256': sha256(root_policies),
            'version': policy_version,
            'count': policy_count,
        },
        'config': {
            'default': config['boot']['default'],
            'kernel': xnu['path'],
            'initrd': xnu['initrd'],
        },
    }
    if vnode_budget is not None:
        report['adt']['kern.maxvnodes'] = vnode_budget
    if args.buttons:
        report['config']['buttons'] = True
    if args.touch:
        report['config']['touch'] = True
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
