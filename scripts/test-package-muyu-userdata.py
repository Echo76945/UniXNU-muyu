#!/usr/bin/env python3
"""Regression checks for persistent userdata packaging."""

import copy
import json
from pathlib import Path
import runpy
import struct
import tomllib
import unittest


SCRIPTS = Path(__file__).resolve().parent
PACKAGE = runpy.run_path(str(SCRIPTS / 'package-muyu-userdata.py'))
REBUILD = runpy.run_path(str(SCRIPTS / 'package-muyu-gm171-rebuild.py'))
VALIDATOR = runpy.run_path(str(SCRIPTS / 'verify-m5-adt.py'))


def menu(flags):
    return ('version = 1\n[[entry]]\nid = "xnu"\ntype = "xnu"\nargs = '
            + json.dumps(flags) + '\n').encode()


def node(name, properties=(), children=()):
    props = [('name', name.encode() + b'\0'), *properties]
    data = bytearray(struct.pack('<II', len(props), len(children)))
    for key, value in props:
        data.extend(struct.pack('<32sI', key.encode(), len(value)))
        data.extend(value + bytes(-len(value) % 4))
    return bytes(data) + b''.join(children)


class UserdataPackagingTests(unittest.TestCase):
    def test_normal_selects_userdata_and_preserves_drivers(self):
        raw = menu('muyu-root-partition=unixnu sheng-data-persist=0 muyu-touch-drv=1 usb=1')
        updated, parsed = PACKAGE['persistent_menu'](raw, False)
        self.assertEqual(tomllib.loads(updated.decode()), parsed)
        self.assertEqual(parsed['entry'][0]['args'].split(),
                         ['muyu-touch-drv=1', 'usb=1', 'sheng-data-persist=2'])

    def test_install_adds_exactly_one_data_reset(self):
        raw = menu('sheng-data-persist=2 data-reset=2 muyu-buttons=1')
        _, parsed = PACKAGE['persistent_menu'](raw, True)
        self.assertEqual(parsed['entry'][0]['args'].split(),
                         ['muyu-buttons=1', 'sheng-data-persist=2', 'data-reset=1'])
        _, normal = PACKAGE['persistent_menu'](raw, False)
        self.assertNotIn('data-reset', normal['entry'][0]['args'])

    def test_duplicate_arguments_fail(self):
        with self.assertRaises(ValueError):
            PACKAGE['persistent_menu'](menu('usb=1 usb=0'), False)

    def test_argument_overflow_fails(self):
        with self.assertRaises(ValueError):
            PACKAGE['persistent_menu'](menu('padding=' + 'a' * 990), True)

    def test_persistent_adt_removes_ephemeral_storage(self):
        child = node('chosen', [('ephemeral-storage', b''), ('dram-size', struct.pack('<Q', 2 << 30))])
        original = node('device-tree', children=[child])
        actual = PACKAGE['persistent_adt'](original, VALIDATOR)
        expected = node('device-tree', children=[node('chosen', [('dram-size', struct.pack('<Q', 2 << 30))])])
        self.assertEqual(actual, expected)
        self.assertEqual(PACKAGE['persistent_adt'](actual, VALIDATOR), actual)

    def test_board_modes_and_explicit_userdata_rejection(self):
        board = tomllib.loads((SCRIPTS.parent / 'board.toml').read_text(encoding='utf-8'))
        raw = menu('placeholder=1')
        _, flags = REBUILD['menu_for_board'](raw, board)
        self.assertIn('sheng-data-persist=2', flags.split())
        historical = copy.deepcopy(board)
        historical['payload']['kernel_args'] = [
            token for token in board['payload']['kernel_args'] if token != 'sheng-data-persist=2'
        ] + ['sheng-data-persist=0', 'muyu-root-partition=unixnu']
        _, flags = REBUILD['menu_for_board'](raw, historical)
        self.assertIn('muyu-root-partition=unixnu', flags.split())
        board['payload']['kernel_args'].append('muyu-root-partition=userdata')
        with self.assertRaises(ValueError):
            REBUILD['menu_for_board'](raw, board)


if __name__ == '__main__':
    unittest.main()
