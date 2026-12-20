#!/usr/bin/env python3
"""Remove the unsupported arm64e.x1 target from SDK text stubs for Xcode 26."""

import argparse
import hashlib
import json
from pathlib import Path

import yaml


class StubLoader(yaml.SafeLoader):
    pass


class StubDumper(yaml.SafeDumper):
    pass


def tagged_mapping(loader, tag, node):
    return loader.construct_mapping(node)


def flow_list(dumper, values):
    return dumper.represent_sequence('tag:yaml.org,2002:seq', values, flow_style=True)


def filter_targets(value):
    if isinstance(value, list):
        return [filtered for item in value if (filtered := filter_targets(item)) is not None]
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if key in ('targets', 'archs'):
                item = [target for target in item if not target.split('-', 1)[0] == 'arm64e.x1']
                if not item:
                    return None
                result[key] = item
            else:
                result[key] = filter_targets(item)
        return result
    return value


StubLoader.add_multi_constructor('!tapi-tbd', tagged_mapping)
StubDumper.add_representer(list, flow_list)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sdk', type=Path)
    parser.add_argument('--report', required=True, type=Path)
    args = parser.parse_args()
    changes = []
    for path in sorted(args.sdk.rglob('*.tbd')):
        if path.is_symlink() or not path.is_file():
            continue
        original = path.read_bytes()
        if b'arm64e.x1' not in original:
            continue
        nodes = list(yaml.compose_all(original.decode(), Loader=StubLoader))
        documents = list(yaml.load_all(original.decode(), Loader=StubLoader))
        output = []
        for node, document in zip(nodes, documents):
            filtered = filter_targets(document)
            if filtered is None:
                raise SystemExit(f'Stub has no supported target: {path}')
            body = yaml.dump(filtered, Dumper=StubDumper, sort_keys=False, width=120)
            output.append(f'--- {node.tag}\n{body}...\n')
        updated = ''.join(output).encode()
        if b'arm64e.x1' in updated:
            raise SystemExit(f'Unsupported target remains in {path}')
        if list(yaml.load_all(updated, Loader=StubLoader)) != [filter_targets(item) for item in documents]:
            raise SystemExit(f'Stub round-trip failed: {path}')
        path.write_bytes(updated)
        changes.append(dict(path=path.relative_to(args.sdk).as_posix(),
                            original_sha256=hashlib.sha256(original).hexdigest(),
                            updated_sha256=hashlib.sha256(updated).hexdigest()))
    report = dict(removed_architecture='arm64e.x1', target='arm64e-apple-ios27.0', stubs=changes)
    args.report.write_text(json.dumps(report, indent=2) + '\n')
    print(f'SDK architecture compatibility applied to {len(changes)} text stubs')


if __name__ == '__main__':
    main()
