#!/usr/bin/env python3
"""Verify the display archive against the staged kernel collection and its bytes."""
import argparse
import hashlib
import json
import mmap
from pathlib import Path
import plistlib
import shutil
import struct
from muyu_touch27_input import FIRMWARE_BYTES, FIRMWARE_SHA256, TIANMA_SHA256

CONSTRUCTOR = '__ZN25IOMobileFramebufferLegacyC2EPK11OSMetaClass'
HID = '__ZN11IOHIDDevice10handleOpenEP9IOServicejPv'
GOP_REVISIONS = {
    'e47c1b8de169cd2bd0b885c7d85e433010e3cdf2',
    'f3e29a2401cf1242b4e2eaf2b89ef2dd2fcacbaa',
    '1f32c5fb0b235708499b3e2492efadae1351d571',
    '2848d67262707487eabdfc2eca4a84da49348bd2',
}
ABI = Path(__file__).with_name('data') / 'ipados-27.0.1-24A446/legacy-display.json'
HID_ABI = ABI.with_name('hid-device.json')
HID_OBSERVER_ABI = ABI.with_name('hid-event-observer.json')
HID_SOURCE_PIN = 'e31e90a24c27ad6cbe981650d12a1a4124065b03'
PHYSICAL_BUTTON_PROFILE = 'keyboard-consumer-report2'
TOUCH_REQUEST_TRACE = 'uncorrelated-input-and-request-stages'
# Reviewed AppleMobileFileIntegrity CoreEntitlements GOT site in the 24A446 fileset.
AMFI_STACK_SHIFT_SITE = 0xfffffe0008136458


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify_gop_touch_trace(build):
    from muyu_gop_touch_trace import (GOP_REVISION, GOP_SOURCE, GOP_SOURCE_SHA256,
                                      STAGED_SOURCE, STAGED_SOURCE_SHA256, STAGING_HELPER)

    expected = dict(revision=GOP_REVISION, source=GOP_SOURCE.as_posix(), source_sha256=GOP_SOURCE_SHA256,
                    staged_source=STAGED_SOURCE.as_posix(), staged_sha256=STAGED_SOURCE_SHA256,
                    helper_sha256=sha(Path(__file__).resolve().parents[1] / STAGING_HELPER))
    if build.get('gop_revision') != GOP_REVISION or build.get('gop_touch_trace') != expected:
        raise ValueError('M6-F GOP trace provenance differs from the reviewed official source and staging patch')
    sources = build.get('source_sha256', {})
    for path, digest in ((GOP_SOURCE, GOP_SOURCE_SHA256), (STAGED_SOURCE, STAGED_SOURCE_SHA256),
                         (STAGING_HELPER, expected['helper_sha256'])):
        if sources.get(path.as_posix()) != digest:
            raise ValueError(f'M6-F build source hash differs for {path.as_posix()}')
    return expected


def verify_touch_swap_timing(data, symbols, build):
    report = {'swap_timing': 'request-paired-copy-retire-timeout'}
    markers = (b'Validate to copy\0', b'Copy to retire\0', b'SWAP timeouts=')
    required = {'_muyu_touch27_latency_retiring', '_native_legacy_swap_timeouts'}
    old_metric = b'Lift to next validate'
    if 'touch_request_trace' in build:
        if 'lift_trace' in build or old_metric in data:
            raise ValueError('Request timeline still contains the legacy lift metric')
        report['touch_request_trace'] = TOUCH_REQUEST_TRACE
        markers += (b'GESTURE id=', b'DISPLAY request=', b'relation=unconfirmed',
                    b'event_consumed=not_observed', b'uncorrelated=', b'MuyuTouch27Latency\0', b'END M6-F\n')
        required |= {'_muyu_touch27_latency_report', '_muyu_touch27_latency_queue',
                     '_muyu_touch27_latency_publish',
                     '_muyu_touch27_latency_validate_begin', '_muyu_touch27_latency_selected',
                     '_muyu_touch27_latency_copy_stage', '_muyu_touch27_latency_retire_end'}
    else:
        markers += (old_metric + b'\0',)
        required.add('_muyu_touch27_latency_lift')
        if 'lift_trace' in build:
            report['lift_trace'] = 'bounded-queue-and-display-milestones'
            markers += (b'Arm to first copy:', b'Lift timeline (ms after release;', b'Q busy/empty=')
            required.add('_muyu_touch27_latency_queue')
    for marker in markers:
        if marker not in data:
            raise ValueError(f'Missing swap timing diagnostic {marker!r}')
    if missing := required - symbols:
        raise ValueError('Missing linked swap timing symbols: ' + ', '.join(sorted(missing)))
    return report


def verify_userland(data):
    from kc_image import Image

    collection = Image(data)
    _, off = collection.entries['com.apple.kernel']
    native = Image(data, off)
    symbols = {name: address for address, choices in native.symbols().items() for name in choices}
    for symbol in ('_pmap_apply_user_tcr', '_pmap_pt_attr_4k_user', '_native_cryptex_os_stage'):
        if symbol not in symbols:
            raise ValueError(f'Linked kernel omits {symbol}')
    for marker in (b'muyu-cryptex-view\0', b'muyu-panic-console\0', b'Muyu first panic', b'Muyu PID 1:',
                   b'lockdown_mode_state_public\0', b'Muyu PID 1 backtrace:'):
        if marker not in data:
            raise ValueError(f'Linked kernel omits {marker!r}')

    stack_shift = symbols.get('_unixnu_kernel_stack_shift')
    if stack_shift is None or native.section(stack_shift)['segment'] != '__DATA_CONST' or \
            native.read(stack_shift, 4) != bytes(4):
        raise ValueError('Stack shift must be initialized by stack_init in read-only-late data')
    slide = int(json.loads(ABI.read_text())['collection_slide'], 16)
    site = AMFI_STACK_SHIFT_SITE + slide
    binding = collection.fixups().get(site)
    if binding != (stack_shift, 0, None, None, None):
        raise ValueError('CoreEntitlements stack shift site is not bound to the native stack allocator')
    return {'amfi_stack_shift_site': hex(site), 'stack_shift_symbol': hex(stack_shift)}


def verify_prelink_data(data):
    from kc_image import Image

    collection = Image(data)
    _, offset = collection.entries['com.apple.kernel']
    native = Image(data, offset)
    symbols = {name: address for address, choices in native.symbols().items() for name in choices}
    fixups = collection.fixups()
    slide = int(json.loads(ABI.read_text())['collection_slide'], 16)
    report = {}
    for original, symbol in ((0xfffffe0007f873f0, '_PE_arm_debug_panic_hook'),
                             (0xfffffe00083586a8, '_kext_assertions_enable')):
        site = original + slide
        target = symbols.get(symbol)
        section = native.section(target) if target is not None else None
        if section is None or section['segment'] != '__DATA' or \
                fixups.get(site) != (target, 0, None, None, None):
            raise ValueError(f'{site:#x} is not bound to native {symbol}')
        report[hex(site)] = {'symbol': symbol, 'target': hex(target)}
    hook = symbols['_PE_arm_debug_panic_hook']
    hook_fixup = fixups.get(hook)
    if hook_fixup is None or hook_fixup[1:] != (1, 0, 0x2abe, 0) or \
            hook_fixup[0] != symbols.get('_PE_arm_panic_hook'):
        raise ValueError('Native panic hook callback disagrees with the retained driver ABI')
    return report


def verify_launch_policy(data):
    from kc_image import Image, scan

    collection = Image(data)
    _, offset = collection.entries['com.apple.kernel']
    native = Image(data, offset)
    symbols = native.symbols()
    addresses = {name: address for address, names in symbols.items() for name in names}
    start = addresses['_load_init_program']
    policy = addresses['_sheng_boot_watchdog_policy']
    end = min(address for address in symbols if address > start and native.section(address) == native.section(start))
    calls, _, _ = scan(native.read(start, end - start), start)
    if not any(target == policy and link for _, target, link in calls):
        raise ValueError('load_init_program does not call the Data launch policy without BootProgress')
    return {'startup': hex(start), 'policy': hex(policy)}


def verify_display_trace(data):
    markers = (
        b'muyu-display-trace\0', b'Muyu display: IOMobileGraphicsFamily load=',
        b'Muyu display: exec ', b'Muyu display: exit ', b'Muyu display: client ',
        b'Muyu display: swap ', b'Muyu display: releasing text console',
        b'Muyu display: transfer ',
    )
    for marker in markers:
        if marker not in data:
            raise ValueError(f'Linked kernel omits display trace marker {marker!r}')
    return True


def verify_gui_sigbus(data):
    for marker in (b'Muyu SIGBUS %s[%d]: exc=', b'Muyu SIGBUS regs [%d]: pc='):
        if marker not in data:
            raise ValueError(f'Linked kernel omits GUI fault marker {marker!r}')
    return True


def verify_logo_status(data):
    for marker in (b'muyu-logo-status\0', b'MUYU LOGO STATUS  t=',
                   b'swap ok=%u rejected=', b'PID1 in process table=', b'last-exec-pid-live=%d'):
        if marker not in data:
            raise ValueError(f'Linked kernel omits Logo status marker {marker!r}')
    return True


def verify_physical_button_profile(data, collection):
    # Keyboard application plus report 2: Menu/Power/Volume Increment/Volume Decrement.
    descriptor = bytes.fromhex('05010906a1018501 050719e029e715002501 750195088102 750895018103 1900296515002565 750895068100 8502050c0940093009e909ea15002501 750195048102 750495018103c0')
    if descriptor not in data or b'MUYU LOGO STATUS  t=%us  first frame pending' not in data:
        raise ValueError('Missing the physical button descriptor or first-frame status')
    if any(s in data for s in (b'BUTTON ELEMENTS if-open=', b'BUTTON CLIENTS open=', b'BUTTON BACKBOARD enq=')):
        raise ValueError('The physical button kernel still contains the reverted queue probe')
    info, = [s for s in collection.segments if s['name'] == '__PRELINK_INFO']
    xml = data[info['fileoff']:info['fileoff'] + info['filesize']]
    end = xml.index(b'</plist>') + len(b'</plist>')
    driver, = (entry for entry in plistlib.loads(xml[:end])['_PrelinkInfoDictionary']
               if entry.get('CFBundleIdentifier') == 'com.apple.iokit.IOHIDEventDriver')
    match = driver['IOKitPersonalities']['HID Buttons']
    if (match.get('IOClass'), match.get('IOProviderClass'), match.get('DeviceUsagePairs'),
            match.get('HIDDefaultBehavior')) != ('IOHIDEventDriver', 'IOHIDInterface',
                                                   [{'DeviceUsagePage': 11, 'DeviceUsage': 1}], ''):
        raise ValueError('Unexpected native 24A446 HID Buttons match')


def verify_logo_process_hooks(data):
    from kc_image import Image, scan

    collection = Image(data)
    native = Image(data, collection.entries['com.apple.kernel'][1])
    symbols = native.symbols()
    addresses = {name: address for address, names in symbols.items() for name in names}
    def required(name):
        if name not in addresses:
            raise ValueError(f'Linked kernel omits Logo diagnostic symbol {name}')
        return addresses[name]

    event = required('_muyu_logo_process_event')
    snapshot = required('_muyu_logo_process_snapshot')
    sites = {}
    for role, name, destination in (('exec', '_exec_mach_imgact', event),
                                    ('exit', '_proc_prepareexit', event),
                                    ('panel', '__ZL16logoStatusWorkerPvi', snapshot)):
        start = required(name)
        section = native.section(start)
        end = min(address for address in symbols if start < address < section['va'] + section['size'])
        calls, _, _ = scan(native.read(start, end - start), start)
        matching = [hex(site) for site, target, linked in calls if target == destination and linked]
        if not matching:
            raise ValueError(f'{name} omits its Logo process diagnostic call')
        sites[role] = matching
    return {'handler': hex(event), 'snapshot': hex(snapshot), **sites}


def verify_logo_ui_trace(data, *, workloops=False, dependencies=False, receiver_workloop=False, ui_history=False):
    from kc_image import Image, scan

    for marker in (b'24A446 UI trace: requested=', b'STACK64 %u/%u', b'WORK %c%02u s=%x h=%x'):
        if marker not in data:
            raise ValueError(f'Linked kernel omits Logo UI diagnostic panel marker {marker!r}')
    collection = Image(data)
    native = Image(data, collection.entries['com.apple.kernel'][1])
    symbols = native.symbols()
    addresses = {name: address for address, names in symbols.items() for name in names}
    links = [('__ZL17logoProcessWorkerPvi', '_boot_process_capture'),
             ('_boot_process_capture', '_boot_ui_trace_publish'),
             ('_muyu_display_trace_family', '_muyu_set_display_method_trace')]
    if workloops or dependencies or receiver_workloop:
        if b'lsd workloops: pass/waiter, owner, servicer, request state' not in data or \
                '_boot_ui_workloop_rows' not in addresses:
            raise ValueError('Linked kernel omits the LaunchServices workloop panel')
        links.extend([('_boot_ui_trace_task', '_capture_workloops'),
                      ('_capture_workloops', '_muyu_workloop_snapshot')])
    if dependencies or receiver_workloop:
        if b'DEP%u T%llx Mach reply=%x' not in data or b'DEP%u F5-8' not in data:
            raise ValueError('Linked kernel omits the LaunchServices dependency panel')
        links.extend([('_capture_workloops', '_muyu_trace_reply_link'),
                      ('_muyu_trace_reply_link', '_ipc_port_translate_receive')])
    if receiver_workloop:
        if b'reply-Q=%llx' not in data or '_muyu_logo_container_rows' not in addresses:
            raise ValueError('Linked kernel omits the Mach receiver workloop panel')
        links.append(('_muyu_trace_reply_link', '_muyu_linked_workloop_identity'))
    if ui_history:
        if b'muyu-logo-ui-history\0' not in data or b'UI history: B=backboardd S=SpringBoard' not in data:
            raise ValueError('Linked kernel omits the startup UI history panel')
        links.extend([('__ZL17logoProcessWorkerPvi', '_muyu_logo_prepare_ui_sample'),
                      ('_boot_ui_trace_task', '_thread_read_times')])
    for source, target in links:
        if source not in addresses or target not in addresses:
            raise ValueError(f'Linked kernel omits {source} or {target}')
        start = addresses[source]
        section = native.section(start)
        end = min(address for address in symbols if start < address < section['va'] + section['size'])
        calls, _, _ = scan(native.read(start, end - start), start)
        if not any(destination == addresses[target] and linked for _, destination, linked in calls):
            raise ValueError(f'{source} does not call {target}')
    for name in ('_boot_ui_trace_main_snapshot', '_muyu_display_method_trace',
                 '__ZN12IOUserClient18callExternalMethodEjP25IOExternalMethodArguments'):
        if name not in addresses:
            raise ValueError(f'Linked kernel omits Logo UI diagnostic symbol {name}')
    return True


def verify(kernel, prelink, build):
    abi = json.loads(ABI.read_text())
    digest = sha(kernel)
    gop_trace = None
    if 'touch_request_trace' in build.get('muyu_touch27', {}):
        gop_trace = verify_gop_touch_trace(build)
    if build['gop_revision'] not in GOP_REVISIONS or build['kernelcache_sha256'] != abi['kernelcache_sha256']:
        raise ValueError('Display source or original kernelcache revision differs')
    if build['virtual_entries'] != len(abi['slots']) or build['original_instructions_modified'] is not False:
        raise ValueError('Missing complete arm64e display vtable validation')
    if prelink['candidate_sha256'] != digest or prelink['format'] != 'MH_FILESET':
        raise ValueError('Prelink record does not describe this kernel')
    if prelink['collection_slide'] != abi['collection_slide']:
        raise ValueError('Display archive and kernel use different collection slides')
    if not {'com.apple.iokit.IOSurface', 'com.apple.iokit.IOMobileGraphicsFamily'} <= set(prelink['closure']):
        raise ValueError('Linked collection omits graphics service dependencies')
    buttons = build.get('muyu_buttons27')
    if [x['symbol'] for x in prelink['prelink_regression']['deferred_original_branches']] != ([] if buttons else [HID]):
        raise ValueError('Unexpected deferred display or HID branches')
    branches = {x['symbol']: x for x in prelink['native_original_branches']}
    slide = int(abi['collection_slide'], 16)
    functions = {name: int(target, 16) for name, target in build['bindings'].items()
                 if not name.startswith('__ZTV') and not name.endswith('10gMetaClassE')}
    if buttons:
        hid_abi = json.loads(HID_ABI.read_text())
        slots = hid_abi['slots']
        if (buttons['fixture_sha256'] != sha(HID_ABI) or buttons['source_pin'] != HID_SOURCE_PIN
                or buttons['virtual_entries'] != len(slots) or HID not in buttons['slot_imports']
                or not {'com.apple.iokit.IOHIDFamily', 'com.apple.iokit.IOHIDEventDriver'} <= set(prelink['closure'])):
            raise ValueError('Missing pinned 24A446 button HID ABI or dependencies')
        expected = {name: int(addr, 16) + slide for name, addr in hid_abi['bindings'].items()}
        if 'observer' in build.get('muyu_touch27', {}):
            observer = json.loads(HID_OBSERVER_ABI.read_text())
            if observer['kernelcache_sha256'] != abi['kernelcache_sha256']:
                raise ValueError('Unexpected kernelcache for HID observer bindings')
            expected.update({name: int(entry['target'], 16) + slide for name, entry in observer['bindings'].items()})
        for name, slot in buttons['slot_imports'].items():
            if '11IOHIDDevice' not in name or not isinstance(slot, int) or not 0 <= slot < len(slots) or name in expected:
                raise ValueError(f'Invalid original HID slot: {name}')
            expected[name] = int(slots[slot][0], 16) + slide
        if {name: int(addr, 16) for name, addr in buttons['bindings'].items()} != expected:
            raise ValueError('HID bindings differ from the original fixture')
        functions.update({name: addr for name, addr in expected.items()
                          if not name.startswith('__ZTV') and not name.endswith('10gMetaClassE')})
    if CONSTRUCTOR not in functions or (HID in branches) != bool(buttons):
        raise ValueError('Unexpected constructor/HID adapter closure')
    for name, addr in abi['bindings'].items():
        if int(build['bindings'][name], 16) != int(addr, 16) + slide:
            raise ValueError(f'Original binding differs from fixture: {name}')
    # XnuPrelink keeps file-backed addresses affine to the collection base.
    base = int(prelink['collection_base'], 16)
    with kernel.open('rb') as stream:
        header = struct.unpack('<5I', stream.read(20))
        if header[0:2] != (0xfeedfacf, 0x100000c) or header[2] & 0xff != 2 or header[3] != 0xc:
            raise ValueError('Kernel is not a thin arm64e MH_FILESET')
        for name, target in functions.items():
            branch = branches.get(name)
            if not branch or int(branch['target'], 16) != target:
                raise ValueError(f'Missing final adapter branch: {name}')
            site = int(branch['source'], 16)
            stream.seek(site - base - 4)
            bti, instruction = struct.unpack('<2I', stream.read(8))
            immediate = instruction & 0x3ffffff
            if immediate & 0x2000000:
                immediate -= 0x4000000
            if (bti != 0xd503245f or instruction & 0xfc000000 != 0x14000000
                    or site + immediate * 4 != target):
                raise ValueError(f'Encoded branch disagrees with prelink report: {name}')
    record = {'kernel_sha256': digest, 'kernel_bytes': kernel.stat().st_size, 'archive_sha256': build['archive_sha256'],
            'gop_revision': build['gop_revision'], 'virtual_entries': build['virtual_entries'], 'original_branches_verified': len(functions),
            'constructor': branches[CONSTRUCTOR], 'hid_deferred': not buttons, 'device_tested': False}
    if gop_trace:
        record['gop_touch_trace'] = gop_trace
    if buttons:
        from kc_image import Image

        data = kernel.read_bytes()
        collection = Image(data)
        _, offset = collection.entries['com.apple.kernel']
        native = Image(data, offset)
        symbols = {name for choices in native.symbols().values() for name in choices}
        for symbol in ('_muyu_buttons27_start', '_muyu_buttons27_status', '__ZTV14MuyuButtonsHID',
                       '__GLOBAL__sub_I_Buttons27.cpp'):
            if symbol not in symbols:
                raise ValueError(f'Linked kernel omits {symbol}')
        record['muyu_buttons27'] = True
        if 'button_profile' in buttons:
            if buttons['button_profile'] != PHYSICAL_BUTTON_PROFILE:
                raise ValueError('Unknown physical button profile')
            verify_physical_button_profile(data, collection)
            record['muyu_button_profile'] = PHYSICAL_BUTTON_PROFILE
        if 'muyu_touch27' in build:
            firmware_hash = build['muyu_touch27'].get('firmware_sha256')
            if firmware_hash not in (FIRMWARE_SHA256, TIANMA_SHA256):
                raise ValueError('Unknown pinned Novatek firmware input')
            expected_touch = dict(firmware_sha256=firmware_hash, firmware_bytes=FIRMWARE_BYTES,
                                  transport='geni-se4-poll', hid='keyboard-digitizer')
            if 'sampling' in build['muyu_touch27']:
                expected_touch['sampling'] = 'native-point-table'
            if 'event_service' in build['muyu_touch27']:
                expected_touch['event_service'] = 'integrated-touchscreen'
                if 'primary_usage' in build['muyu_touch27']:
                    expected_touch['primary_usage'] = 'digitizer-first'
                    # One touchscreen application, ten Finger collections and
                    # Contact Count, followed by the keyboard application.
                    touchscreen = bytes.fromhex('050d0904a1018503')
                    finger = bytes.fromhex(
                        '0922a102 094215002501750195018102 09478102750695018103 '
                        '095175089501150026ff008102 05010930150026ff7f751095018102 '
                        '09318102050dc0')
                    boundary = bytes.fromhex('095475089501150026ff008102c0 05010906a1018501')
                    if touchscreen + 10 * finger + boundary not in data:
                        raise ValueError('Linked HID descriptor does not publish the touchscreen first')
                    for marker in (b'TOUCH SERVICE primary=', b'TOUCH PARSE if-open='):
                        if marker not in data:
                            raise ValueError(f'Missing touchscreen diagnostic {marker!r}')
                elif b'TOUCH CLASS ' not in data:
                    raise ValueError('Missing touchscreen event service classification diagnostic')
            if 'observer' in build['muyu_touch27']:
                expected_touch['observer'] = 'native-event-client'
                if b'TOUCH EVENTS observer=' not in data:
                    raise ValueError('Missing touchscreen event observer diagnostic')
            if 'delivery' in build['muyu_touch27']:
                expected_touch['delivery'] = 'backboard-queue-snapshot'
                for marker in (b'TOUCH QUEUE waiting for sample', b'TOUCH QUEUE clients=', b'enq/drop=n/a'):
                    if marker not in data:
                        raise ValueError(f'Missing touchscreen queue diagnostic {marker!r}')
            if 'liveness' in build['muyu_touch27']:
                expected_touch['liveness'] = 'point-and-hid-progress'
                for marker in (b'TOUCH LIVE t=', b'TOUCH PIPE read='):
                    if marker not in data:
                        raise ValueError(f'Missing touchscreen progress diagnostic {marker!r}')
            if 'latency' in build['muyu_touch27']:
                expected_touch['latency'] = 'windowed-stage-histograms'
                for marker in (b'muyu-touch-latency\0', b'MUYU LATENCY (ms):', b'HID gate\0', b'GOP copy\0'):
                    if marker not in data:
                        raise ValueError(f'Missing touchscreen latency diagnostic {marker!r}')
                if 'swap_timing' in build['muyu_touch27']:
                    expected_touch.update(verify_touch_swap_timing(data, symbols, build['muyu_touch27']))
            if build['muyu_touch27'] != expected_touch:
                raise ValueError('Unexpected touch build inputs')
            addresses = {name: address for address, choices in native.symbols().items() for name in choices}
            required = {'_muyu_touch27_start', '_muyu_touch27_status', '_native_novatek_touch_start',
                        '_native_touch_publish', '_geni_spi_transfer', '_nvt_touch_process',
                        '_native_touch_firmware', '_native_touch_firmware_size',
                        '__GLOBAL__sub_I_NativeNovatekTouch.cpp'}
            if 'sampling' in expected_touch:
                required |= {'_nvt_read_points', '_nvt_decode_points', '_muyu_touch27_point_sample'}
                for marker in (b'muyu-touch-points\0', b'TOUCH POINTS reads=', b'TOUCH SOURCE=native',
                               b'_muyu_touch27_point_sample'):
                    if marker not in data:
                        raise ValueError(f'Missing native point table diagnostic: {marker!r}')
            if 'liveness' in expected_touch:
                required.add('_muyu_touch27_point_begin')
            if 'latency' in expected_touch:
                required |= {'_muyu_touch27_latency_arm', '_muyu_touch27_latency_clock', '_muyu_touch27_latency_sample'}
            if not required <= addresses.keys():
                raise ValueError('Missing linked touch symbols: ' + ', '.join(sorted(required - addresses.keys())))
            (size,) = struct.unpack('<I', collection.read(addresses['_native_touch_firmware_size'], 4))
            if size != FIRMWARE_BYTES or hashlib.sha256(collection.read(addresses['_native_touch_firmware'], size)).hexdigest() != firmware_hash:
                raise ValueError('Incorrect linked Novatek firmware bytes')
            for marker in (b'muyu-touch-drv\0', b'TOUCH NVT st=', b'TOUCH RAW contacts=', b'TOUCH HID st='):
                if marker not in data:
                    raise ValueError(f'Missing linked touch diagnostic: {marker!r}')
            record['muyu_touch27'] = expected_touch
    return record


def verify_button_delivery(kernel):
    with kernel.open('rb') as target, mmap.mmap(target.fileno(), 0, access=mmap.ACCESS_READ) as image:
        for marker in (b'BUTTON ELEMENTS if-open=', b'BUTTON CLIENTS open=', b'BUTTON BACKBOARD enq='):
            if image.find(marker) < 0:
                raise ValueError(f'The kernel omits button delivery diagnostics: {marker!r}')
    return True


def verify_s0_cpu_probe(data):
    from kc_image import Image, scan

    collection = Image(data)
    _, off = collection.entries['com.apple.kernel']
    native = Image(data, off)
    symbols = native.symbols()
    addresses = {name: address for address, names in symbols.items() for name in names}
    pipeline = ('_native_legacy_transfer_observed', '_muyu_s0_cpu_present', '_muyu_s0_cpu_sample')
    for name in (*pipeline, '_cpu_datap', '_processor_avail_count', '_armcpu_core_timer'):
        if name not in addresses:
            raise ValueError(f'S0 linked kernel omits {name}')
    for caller, callee in zip(pipeline, pipeline[1:]):
        start = addresses[caller]
        section = native.section(start)
        if section is None or section['segment'] != '__TEXT_EXEC':
            raise ValueError(f'S0 {caller} is not executable kernel text')
        end = min((address for address in symbols if start < address < section['va'] + section['size']),
                  default=section['va'] + section['size'])
        calls, _, _ = scan(native.read(start, min(end - start, 4096)), start)
        if not any(target == addresses[callee] for _, target, _ in calls):
            raise ValueError(f'S0 {caller} does not call {callee}')
    for marker in (b'muyu-s0-diag\0', b'MUYU S0 CPU - two post-copy samples\0',
                   b'MUYU S0 XNU: text console ready', b'MUYU S0 A: first observed GOP copy, waiting for B\0'):
        if marker not in data:
            raise ValueError(f'S0 linked kernel omits {marker!r}')
    return {'profile': 'single-core-post-copy-observation',
            'boot_stages': ['xnu-text-console', 'first-observed-gop-cpu-copy'],
            'present': hex(addresses[pipeline[1]]), 'sample': hex(addresses[pipeline[2]])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path)
    parser.add_argument('--copy-report', action='store_true', help='Verify the exact CI archive and record export metadata')
    parser.add_argument('--userland', action='store_true', help='Require the Muyu userland and panic console support')
    parser.add_argument('--prelink-data', action='store_true', help='Require the native Watchdog and IOHIDFamily data bindings')
    parser.add_argument('--launch-policy', action='store_true', help='Require the call to the Data launch policy')
    parser.add_argument('--display-trace', action='store_true', help='Require the opt-in display trace in the linked kernel')
    parser.add_argument('--logo-status', action='store_true', help='Require the opt-in stalled-frame status panel')
    parser.add_argument('--logo-ui-trace', action='store_true', help='Require process wait and display method diagnostics')
    parser.add_argument('--logo-workloops', action='store_true', help='Require LaunchServices workloop diagnostics')
    parser.add_argument('--logo-wait-dependencies', action='store_true', help='Require workloop and Mach reply dependencies')
    parser.add_argument('--logo-receiver-workloop', action='store_true', help='Require Mach reply receiver workloop and container diagnostics')
    parser.add_argument('--logo-ui-history', action='store_true', help='Require multiple startup UI snapshots')
    parser.add_argument('--buttons', action='store_true', help='Require the linked 24A446 physical button service')
    parser.add_argument('--button-delivery', action='store_true', help='Require the physical button delivery diagnostics')
    parser.add_argument('--button-profile', action='store_true', help='Require the native physical button match and no-frame status')
    parser.add_argument('--touch', action='store_true', help='Require the verified Novatek transport and firmware')
    parser.add_argument('--touch-latency', action='store_true', help='Require the linked touch and display stage telemetry')
    parser.add_argument('--swap-timing', action='store_true', help='Require M6-D request-paired display telemetry')
    touch_trace = parser.add_mutually_exclusive_group()
    touch_trace.add_argument('--lift-trace', action='store_true', help='Require the legacy M6E lift timeline')
    touch_trace.add_argument('--touch-request-trace', action='store_true', help='Require the M6-F input and display request timelines')
    parser.add_argument('--s0-cpu-probe', action='store_true', help='Require the opt-in single-core CPU observation')
    parser.add_argument('--gui-sigbus', action='store_true', help='Require the fatal GUI signal trace')
    args = parser.parse_args()
    output = args.work / 'kernel'
    archive = args.work / 'tree/build/native-legacy-display/libNativeLegacyDisplay.late.a'
    build_path = archive.with_name('build-report.json') if args.copy_report else output / 'gop-build-report.json'
    build = json.loads(build_path.read_text())
    if args.copy_report and build['archive_sha256'] != sha(archive):
        raise SystemExit('Compiled display archive differs from the build report')
    report = verify(output / 'kernel.macho', json.loads((output / 'kernel.json').read_text()), build)
    if (args.buttons or args.button_delivery) and report.get('muyu_buttons27') is not True:
        raise SystemExit('The kernel has no verified 24A446 button service')
    if args.button_profile and report.get('muyu_button_profile') != PHYSICAL_BUTTON_PROFILE:
        raise SystemExit('The kernel has no verified 24A446 physical button profile')
    if args.touch and 'muyu_touch27' not in report:
        raise SystemExit('The kernel has no verified 24A446 touch driver')
    if args.touch_latency and report.get('muyu_touch27', {}).get('latency') != 'windowed-stage-histograms':
        raise SystemExit('The kernel has no verified touch latency telemetry')
    if args.swap_timing and report.get('muyu_touch27', {}).get('swap_timing') != 'request-paired-copy-retire-timeout':
        raise SystemExit('The kernel has no verified request-paired swap telemetry')
    if args.lift_trace and report.get('muyu_touch27', {}).get('lift_trace') != 'bounded-queue-and-display-milestones':
        raise SystemExit('The kernel has no verified lift timeline')
    if args.touch_request_trace and report.get('muyu_touch27', {}).get('touch_request_trace') != TOUCH_REQUEST_TRACE:
        raise SystemExit('The kernel has no verified M6-F touch and display request timelines')
    if args.button_delivery:
        try:
            report['muyu_button_delivery'] = verify_button_delivery(output / 'kernel.macho')
        except ValueError as exc:
            raise SystemExit(str(exc)) from None
    dependencies = args.logo_wait_dependencies or args.logo_receiver_workloop
    if (args.userland or args.prelink_data or args.launch_policy or args.display_trace or args.gui_sigbus
            or args.logo_status or args.logo_ui_trace or args.logo_workloops or dependencies or args.logo_ui_history
            or args.s0_cpu_probe):
        data = (output / 'kernel.macho').read_bytes()
        if args.s0_cpu_probe:
            report['muyu_s0_cpu_probe'] = verify_s0_cpu_probe(data)
        if args.userland:
            report.update(verify_userland(data))
        if args.prelink_data:
            report['prelink_data_bindings'] = verify_prelink_data(data)
        if args.launch_policy:
            report['launch_policy'] = verify_launch_policy(data)
        if args.display_trace:
            report['display_trace'] = verify_display_trace(data)
        if args.gui_sigbus:
            report['gui_sigbus'] = verify_gui_sigbus(data)
        if args.logo_status:
            verify_logo_status(data)
            report['logo_process_hooks'] = verify_logo_process_hooks(data)
        if args.logo_ui_trace or args.logo_workloops or dependencies or args.logo_ui_history:
            report['logo_ui_trace'] = verify_logo_ui_trace(data, workloops=args.logo_workloops,
                                                          dependencies=dependencies,
                                                          receiver_workloop=args.logo_receiver_workloop,
                                                          ui_history=args.logo_ui_history)
        if args.logo_workloops or dependencies:
            report['logo_workloops'] = True
        if dependencies:
            report['logo_wait_dependencies'] = True
        if args.logo_receiver_workloop:
            report['logo_receiver_workloop'] = True
        if args.logo_ui_history:
            report['logo_ui_history'] = True
    text = json.dumps(report, indent=2) + '\n'
    if args.copy_report:
        shutil.copyfile(build_path, output / 'gop-build-report.json')
        (output / 'muyu-logo-verification.json').write_text(text)
    print(text, end='')


if __name__ == '__main__':
    main()
