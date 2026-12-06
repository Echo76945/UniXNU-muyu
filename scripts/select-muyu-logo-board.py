#!/usr/bin/env python3
"""Select the display archive in an isolated CI device checkout (24A446)."""
import argparse
from pathlib import Path
import re
import tomllib

ARCHIVE = 'build-muyu-gop-legacy-27.py'
CONSTRUCTOR = '__ZN25IOMobileFramebufferLegacyC2EPK11OSMetaClass'
HID = '__ZN11IOHIDDevice10handleOpenEP9IOServicejPv'
SECTION = '[[kernel.prelink.deferred_original_branches]]'


def select(text):
    original = tomllib.loads(text)
    if original['board']['os_profile'] != 'ipados-27.0.1-24A446':
        raise ValueError('The display archive expects iPadOS 27.0.1 (24A446)')
    if 'GopFramebuffer' in original['components']['include'] or ARCHIVE in original['kernel']['archives']:
        raise ValueError('Display must be selected exactly once')

    def replace_one(pattern, replacement, data):
        result, count = re.subn(pattern, replacement, data, flags=re.M)
        if count != 1:
            raise ValueError(f'Expected one board declaration: {pattern}')
        return result

    text = replace_one(r'^include = \[([^\n]+)\]$', r'include = [\1, "GopFramebuffer"]', text)
    text = replace_one(r'(^  "build-fileset-release-reference\.py --tree \. --lto",$)',
                       f'  "{ARCHIVE}",\n' + r'\1', text)
    text = replace_one(r'^\[kernel\.prelink\]$',
                       f'[kernel.embedded_components]\nGopFramebuffer = "{ARCHIVE}"\n\n[kernel.prelink]', text)
    text = replace_one(re.escape(SECTION) + rf'\nsymbol = "{CONSTRUCTOR}"\n(?:[^\n]+\n){{3}}\n', '', text)
    variant = tomllib.loads(text)
    expected = original
    expected['components']['include'].append('GopFramebuffer')
    kernel = expected['kernel']
    kernel['archives'].insert(kernel['archives'].index('build-fileset-release-reference.py --tree . --lto'), ARCHIVE)
    kernel['embedded_components'] = {'GopFramebuffer': ARCHIVE}
    prelink = kernel['prelink']
    prelink['deferred_original_branches'] = [x for x in prelink['deferred_original_branches']
                                             if x['symbol'] != CONSTRUCTOR]
    if variant != expected or [x['symbol'] for x in prelink['deferred_original_branches']] != [HID]:
        raise ValueError('The display plan must require the display binding and defer only the HID binding')
    return text


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('board', type=Path, help='board.toml in a disposable device checkout')
    args = parser.parse_args()
    args.board.write_text(select(args.board.read_text(encoding='utf-8')), encoding='utf-8', newline='\n')
