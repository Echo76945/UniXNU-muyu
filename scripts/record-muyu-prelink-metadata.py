#!/usr/bin/env python3
"""Record the board's deferred prelink branches in a successful prelink plan."""

import argparse
import json
import os
from pathlib import Path
import tempfile
import tomllib


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('record', type=Path)
    parser.add_argument('board', type=Path)
    args = parser.parse_args()

    record = json.loads(args.record.read_text(encoding='utf-8'))
    with args.board.open('rb') as stream:
        board = tomllib.load(stream)
    deferred = board.get('kernel', {}).get('prelink', {}).get('deferred_original_branches', [])
    if not isinstance(deferred, list) or any(
            not isinstance(entry, dict) or not isinstance(entry.get('symbol'), str) or not entry['symbol']
            for entry in deferred):
        raise SystemExit('Board deferred_original_branches must be a list of branch records with symbols')
    if record.get('format') != 'MH_FILESET' or 'collection_slide' not in record:
        raise SystemExit('Refuse to annotate a record that is not a successful fileset prelink plan')

    metadata = {
        'deferred_original_branches': deferred,
    }
    if 'prelink_regression' in record and record['prelink_regression'] != metadata:
        raise SystemExit('Existing prelink regression metadata disagrees with the board')
    record['prelink_regression'] = metadata

    name = None
    try:
        with tempfile.NamedTemporaryFile(
                dir=args.record.parent, prefix='.' + args.record.name + '.', delete=False) as stream:
            name = stream.name
            stream.write((json.dumps(record, indent=2) + '\n').encode())
        os.replace(name, args.record)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)
    print(f'Recorded {len(deferred)} deferred original branches in {args.record}')


if __name__ == '__main__':
    main()
