"""Isolated exact 0.4.9 data reader. No subject or producer import."""
import importlib.metadata
import json
import pathlib
import sys


def main():
    root, out = (pathlib.Path(p).resolve() for p in sys.argv[1:])
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(root / 'reader'))
    from m2m_python_parser import common
    if pathlib.Path(common.__file__).resolve() != root / 'reader/m2m_python_parser/common.py':
        raise ValueError('reader origin')
    bundle, report = common.read_neutral_package(root / 'subjects/petclinic-python')
    view = bundle['analysis']['interpretation']['source_view']
    exclusions = {f['path']: [r['span'] for r in f['exclusions']] for f in view['files']}
    rows = []
    files = {f['id']: f for f in bundle['source_files']}
    for f in files.values():
        rows.append({'id': f['id'], 'path': f['path'], 'segments': common.admitted_segments((0, f['byte_length']), exclusions.get(f['path'], []))})
    for e in bundle['entities']:
        if 'span' in e:
            rows.append({'id': e['id'], 'path': files[e['file_id']]['path'], 'segments': common.admitted_segments(e['span'], exclusions.get(files[e['file_id']]['path'], []))})
    result = {'report': report, 'segments': rows, 'runtime': sys.version, 'executable': sys.executable,
              'jsonschema': importlib.metadata.version('jsonschema'), 'validator': common.validator_identity(),
              'reader_origin': common.__file__, 'reader_invocations': 1,
              'loaded_parser_modules': sorted(k for k in sys.modules if k.startswith('m2m_python_parser'))}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


if __name__ == '__main__':
    main()
