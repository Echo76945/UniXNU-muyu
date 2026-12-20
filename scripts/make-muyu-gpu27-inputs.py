#!/usr/bin/env python3
"""Build the GPU build-input record for muyu from its own hardware DT.

The recorded record follows the format consumed by prepare-muyu-gmu.py and
build-adreno740-kits.py. Board constants come from board.toml and
scripts/data/muyu-gpu-inputs.json; the GPU-family register, RSC and BCM tables
come from the user-accepted uke 24A446 baseline (c7aefb9, A732 catalog entry,
same 0x43030b00 / gen7_11_0 chip id); the board OPP table, GMU frequency table,
DDR bandwidths and reserved-memory windows are parsed from muyu's hardware DT.

No hardware register is observed here. Run with --dtb <hardware dtb> when the
stock image's vendor_boot DT is available; the generated JSON is reproducible
from the recorded inputs and git pins.
"""
import argparse
import hashlib
import json
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MUYU = ROOT / 'scripts/data/muyu-gpu-inputs.json'
BASELINE = ROOT / 'scripts/data/adreno-gen7_11_0-gpu-baseline.json'
DEFAULT_DTB = ROOT / 'fw/stock/dtb_04.dtb'
GPU_NODE = '/soc/qcom,kgsl-3d0@3d00000'
GMU_NODE = '/soc/qcom,gmu@3d69000'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fdtget(dtb, node, prop, kind='x'):
    out = subprocess.check_output(
        ['fdtget', '-t', kind, str(dtb), node, prop], text=True).split()
    return [int(v, 16) for v in out] if kind in ('x', 'i') else out


def subnodes(dtb, node):
    return subprocess.check_output(['fdtget', '-l', str(dtb), node], text=True).split()


def parse_reserved(dtb, node):
    reg = fdtget(dtb, node, 'reg')
    if len(reg) != 4:
        raise SystemExit(f'{node}: expected two address/size cells, got {reg!r}')
    return {'node': node, 'base': (reg[0] << 32) | reg[1],
            'bytes': (reg[2] << 32) | reg[3]}


def parse_opps(dtb):
    bus = fdtget(dtb, GPU_NODE, 'qcom,bus-table-ddr')
    if len(bus) < 2 or any(bus[i] >= bus[i + 1] for i in range(len(bus) - 1)):
        raise SystemExit('DDR bus table is not strictly ascending')
    table = GPU_NODE + '/qcom,gpu-pwrlevels'
    gpu = []
    for child in sorted(subnodes(dtb, table), key=lambda n: int(n.rsplit('@', 1)[1])):
        node = f'{table}/{child}'
        hz = fdtget(dtb, node, 'qcom,gpu-freq')[0]
        level = fdtget(dtb, node, 'qcom,level')[0]
        index = fdtget(dtb, node, 'qcom,bus-freq')[0]
        if not hz or not 0 < level <= 0xFFFF or not 0 < index < len(bus) or not bus[index]:
            raise SystemExit(f'{child}: invalid frequency/level/bus index')
        try:
            acd = fdtget(dtb, node, 'qcom,acd-level')[0]
            present = True
        except subprocess.CalledProcessError:
            acd, present = 0, False
        gpu.append({'hz': hz, 'level': level, 'bus_index': index,
                    'kbps': bus[index], 'acd_present': present, 'acd': acd})
    gpu.sort(key=lambda e: e['hz'])
    if len({e['hz'] for e in gpu}) != len(gpu) or any(
            gpu[i]['level'] <= gpu[i - 1]['level'] for i in range(1, len(gpu))):
        raise SystemExit('GPU OPPs are not strictly ordered by frequency and level')
    dummy = {'hz': 0, 'level': 0, 'kbps': 0, 'acd_present': 0, 'acd': 0}
    if len(gpu) + 1 > 16:
        raise SystemExit('more GPU OPPs than the HFI vote arc accepts')

    pairs = fdtget(dtb, GMU_NODE, 'qcom,gmu-freq-table')
    if not pairs or len(pairs) % 2:
        raise SystemExit('qcom,gmu-freq-table is not a list of (freq, level) pairs')
    gmu = [{'hz': pairs[i], 'level': pairs[i + 1], 'kbps': 0,
            'acd_present': False, 'acd': 0} for i in range(0, len(pairs), 2)]
    gmu.sort(key=lambda e: e['hz'])
    if any(not e['hz'] or not 0 < e['level'] <= 0xFFFF for e in gmu) or any(
            gmu[i]['level'] <= gmu[i - 1]['level'] for i in range(1, len(gmu))):
        raise SystemExit('GMU OPPs are not strictly ordered')
    if len(gmu) + 1 > 16:
        raise SystemExit('more GMU OPPs than the HFI vote arc accepts')
    gmu_dummy = {'hz': 0, 'level': 0, 'kbps': 0, 'acd_present': 0, 'acd': 0}
    bandwidths = sorted({0} | {e['kbps'] for e in gpu})
    if len(bandwidths) > 16:
        raise SystemExit('more bandwidth levels than AdrenoHfiBuildBandwidth accepts')
    return [dummy] + gpu, [gmu_dummy] + gmu, bandwidths


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dtb', type=Path, default=DEFAULT_DTB)
    parser.add_argument('--out', type=Path, default=ROOT / 'scripts/data/muyu-gpu27-inputs.json')
    args = parser.parse_args()
    dtb = args.dtb
    if not dtb.is_file():
        raise SystemExit(f'{dtb} is missing: pass --dtb with the stock vendor_boot dtb #4')
    muyu = json.loads(MUYU.read_text())
    baseline = json.loads(BASELINE.read_text())
    board = tomllib.loads((ROOT / 'board.toml').read_text())
    gpu_board = board['gpu']
    pins = gpu_board['firmware_pins']

    gpu_opps, gmu_opps, bandwidths = parse_opps(dtb)
    board_input = {
        'chip_id': gpu_board['chip_id'],
        'model': gpu_board['model'],
        'gmem_bytes': gpu_board['gmem_bytes'],
        'gmu_chip_id': gpu_board['gmu_chip_id'],
        'gmu_cgc_mode': gpu_board['gmu_cgc_mode'],
        'preempt_record_bytes': gpu_board['preempt_record_bytes'],
        'ubwc_version': gpu_board['ubwc_version'],
        'ubwc_swizzle': gpu_board['ubwc_swizzle'],
        'highest_bank_bit': gpu_board['highest_bank_bit'],
        'gpu_base': gpu_board['gpu_base'],
        'gpu_size': gpu_board['gpu_size'],
        'gmu_base': gpu_board['gmu_base'],
        'gmu_size': gpu_board['gmu_size'],
        'gmu_pdc_base': gpu_board['gmu_pdc_base'],
        'gmu_pdc_size': gpu_board['gmu_pdc_size'],
        'gpucc_base': gpu_board['gpucc_base'],
        'gcc_base': gpu_board['gcc_base'],
        'sid_user': gpu_board['sid_user'],
        'sid_secure': gpu_board['sid_secure'],
        'sid_gmu': gpu_board['sid_gmu'],
    }
    windows = [
        {'name': 'gmu', **muyu['board']['gmu']['gmu']},
        {'name': 'rscc', **muyu['board']['gpu']['rscc']},
        {'name': 'gmu_pdc', **muyu['board']['gmu']['gmu_pdc']},
        {'name': 'kgsl_3d0_reg_memory', **muyu['board']['gpu']['kgsl_3d0_reg_memory']},
        {'name': 'cx_misc', **muyu['board']['gpu']['cx_misc']},
    ]
    if len(windows) != 5:
        raise SystemExit('expected the five ShengGmu windows')
    dt_static = baseline['dt_static']
    command_db = parse_reserved(dtb, '/reserved-memory/aop_cmd_db_region@81c60000')
    zap = parse_reserved(dtb, '/reserved-memory/gpu_microcode_region@9899a000')
    firmware = {}
    for role, name in (('sqe', 'gen71100_sqe.fw'), ('gmu', 'gen71100_gmu.bin'),
                       ('zap', 'gen71100_zap.mbn')):
        pin = pins[name]
        firmware[role] = {'name': name, 'bytes': pin['bytes'], 'sha256': pin['sha256']}
    chip = dict(muyu['chip'])
    if chip['model'] != gpu_board['model']:
        raise SystemExit(f"recorded chip model {chip['model']} != board model {gpu_board['model']}")
    record = {
        'format_version': 1,
        'chip': chip,
        'board': board_input,
        'dt': {
            'dtb_sha256': sha(dtb),
            'gpu_node': dt_static['gpu_node'],
            'gmu_node': dt_static['gmu_node'],
            'smmu_node': dt_static['smmu_node'],
            'gpu_reg_names': dt_static['gpu_reg_names'],
            'gmu_reg_names': dt_static['gmu_reg_names'],
            'windows': windows,
            'streams': {k: muyu['board'][f'sid_{k}'] for k in ('user', 'secure', 'gmu')},
            'gpu_opps': gpu_opps,
            'gmu_opps': gmu_opps,
            'bandwidths_kbps': bandwidths,
            'command_db': command_db,
            'zap': zap,
            'gpucc': dt_static['gpucc'],
            'gcc': dt_static['gcc'],
        },
        'catalog': baseline['catalog'],
        'registers': baseline['registers'],
        'firmware': firmware,
        'provenance': {
            'gpu_family': baseline['source'],
            'hardware_dtb': {'source': 'stock vendor_boot dtb #4',
                             'sha256': sha(dtb)},
            'muyu_inputs': 'scripts/data/muyu-gpu-inputs.json',
            'note': 'Board OPPs, GMU clocks, DDR bandwidths and reserved memory are '
                    'from muyu DT; the A732 catalog entry is the same 0x43030b00 / '
                    'gen7_11_0 profile accepted on uke; DT publishes model Adreno735.',
        },
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(record, indent=2) + '\n')
    print(f'{args.out}: {chip["model"]} {chip["chip_id"]}, {len(gpu_opps)-1} GPU OPPs, '
          f'{len(gmu_opps)-1} GMU OPPs, {len(bandwidths)} bandwidths')
    print('  windows:', ', '.join(f'{w["name"]}@0x{w["base"]:x}+0x{w["bytes"]:x}'
                                  for w in windows))
    print('  firmware:', ', '.join(f'{v["name"]}({v["bytes"]})' for v in firmware.values()))


if __name__ == '__main__':
    main()
