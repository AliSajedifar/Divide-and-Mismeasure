"""Execute only exact inert input functions from the retained method workers."""
from __future__ import annotations

import ast
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from .common import binding, read, require


def load_functions(path, names, globals_dict):
    source = path.read_text(encoding='utf-8')
    parsed = ast.parse(source, filename=str(path))
    bodies = [n for n in parsed.body if isinstance(n, ast.FunctionDef) and n.name in names]
    require({b.name for b in bodies} == set(names), 'missing retained input-only function')
    code = compile(ast.Module(body=bodies, type_ignores=[]), str(path), 'exec')
    exec(code, globals_dict)
    return {'path': str(path), **binding(path), 'functions': sorted(names), 'execution_boundary': 'Only selected exact AST function definitions compiled; module imports/main/model code not executed'}


def check(package, method, language, expected, methods_root, work):
    package = package.resolve()
    members = read(package / 'manifest.json')['members']
    touched = []

    def member(name):
        require(name in members, 'consumer undeclared member')
        p = package / name
        require(binding(p) == members[name], 'consumer member changed')
        touched.append(name)
        return p

    env = {'Path': Path, 'json': json, 'hashlib': hashlib, 'np': np, 'read': read, 'member': member, 'MEMBERS': members,
           'Counter': Counter, 'defaultdict': defaultdict, 'ROW': {'language': language, 'subject': 'petclinic-c0'}}
    worker_root = methods_root / 'exp-code/seed0-first-wave-v1.3'
    function_receipts = []
    observations = {}
    function_receipts.append(load_functions(worker_root / 'worker_common.py', ['mapped_axis', 'parquet', 'unit_kind'], env))
    axis, _ = env['mapped_axis']()
    wanted = expected['op_axis'] if method == 'magnet' else expected['axis']
    require(axis == wanted, 'real consumer row identity')
    if method in ('rldec', 'msextractor', 'mo2om'):
        for name in members:
            if name.endswith('.parquet'):
                frame = env['parquet'](name)
                require(list(frame.index) == expected['axis'], 'real pandas index')
                require(str(frame.values.dtype) == 'float64', 'real consumer float64')
                observations[name] = {'shape': list(frame.shape), 'dtype': str(frame.values.dtype), 'row_axis': 'PASS', 'pandas_index': 'PASS'}
    if method == 'monoembed':
        worker = worker_root / 'hosted/payload/runtime/worker.py'
        function_receipts.append(load_functions(worker, ['selected_documents'], env))
        spec = read(member('input-contract.json'))
        locator = spec['documents']
        # Resolve the explicit manifest member now; absolute runtime locator prevents stale-root fallback.
        document_path = member(locator)
        env['ROOT'] = package
        texts, keys = env['selected_documents']({'language': language, 'subject_id': spec['native_subject_id'], 'source_document': str(document_path)})
        require(texts == [d['content'] for d in expected['docs']], 'real MonoEmbed exact content')
        require(len(keys) == len(set(keys)) == len(wanted), 'real MonoEmbed identity cardinality')
        observations['document_load'] = {'count': len(keys), 'source_member': locator, 'stable_native_ids': wanted,
                                         'loaded_content_sha256': [hashlib.sha256(t.encode()).hexdigest() for t in texts]}
    if method == 'mo2om':
        require(language != 'java', 'Java destructive native frontend requires method-owner integration')
        path = worker_root / 'mo2om_worker.py'
        main = next(n for n in ast.parse(path.read_text()).body if isinstance(n, ast.FunctionDef) and n.name == 'main')
        branch = next(n for n in main.body if isinstance(n, ast.If) and "ROW['language']" in ast.unparse(n.test))
        block = []
        for statement in branch.orelse:
            block.append(statement)
            if isinstance(statement, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'classes' for t in statement.targets):
                break
        require(block and 'classes' in ast.unparse(block[-1]), 'input-only Mo2oM extraction boundary')
        env.update(mapped_axis=env['mapped_axis'])
        exec(compile(ast.Module(body=block, type_ignores=[]), str(path), 'exec'), env)
        require(list(env['classes']) == wanted, 'actual Mo2oM extractor axis')
        require([v['source'] for v in env['classes'].values()] == [d['content'] for d in expected['docs']], 'actual Mo2oM source rows')
        observations['mo2om_source_rows'] = len(env['classes'])
        function_receipts.append({'path': str(path), **binding(path), 'boundary': 'Exact non-Java input block through classes dictionary; stops before graph normalization, model imports and K'})
    if method == 'hierdec':
        descriptor = read(member('hierdec-input.json'))
        require(descriptor['atoms'] == wanted, 'HierDec atoms')
        for modality, key in [('structural', 'C'), ('semantic', 'T')]:
            require(read(member(modality+'/class_names.json')) == wanted, 'HierDec modality axis')
            values = np.load(member(descriptor[modality]), allow_pickle=False)
            require(values.shape == expected[key].shape and np.allclose(values, expected[key], atol=1e-14, rtol=1e-12), 'HierDec inert NPY reader')
        observations['modalities'] = 'C raw structural counts and T term vectors; no consumer similarity/selector executed'
    if method == 'magnet':
        from ..core.serialization import read_adjacency_npz
        a = read_adjacency_npz(member('adjacency.npz'))
        require(np.array_equal(a, expected['A']), 'MAGNET static graph readback')
        observations['readiness'] = 'STATIC_GRAPH_AND_DOCUMENT_INPUT_ONLY; learned features/native selector prerequisites NOT_SUPPLIED; selector NOT_RUN'
    if method == 'data-centric':
        function_receipts.append(load_functions(worker_root / 'data_centric_worker.py', ['jsonlines', 'contracts'], env))
        receipts = {}
        env['write'] = lambda name, value: receipts.__setitem__(name, value)
        env['jsonlines'] = env['jsonlines']
        if language == 'go':
            source = member('file_calls.parquet')
            spec = read(member('source-structure-reference.json'))['members']['file_calls.parquet']
            temp = work / 'checks/go-dcp-input-loading'
            temp.mkdir(parents=True, exist_ok=True)
            from .common import write
            staged = {'rows': wanted, 'columns': wanted, 'values': expected['C'].tolist(), 'source_sha256': binding(source)['sha256'], 'source_relative_path': 'file_calls.parquet'}
            write(temp/'bound-call-matrix.json', staged)
            write(temp/'staging-receipt.json', {'output': binding(temp/'bound-call-matrix.json')})
            env.update(OUT=temp, INPUTS=package, dependency=lambda value: source if value == spec else (_ for _ in ()).throw(ValueError('undeclared dependency')))
        result = env['contracts']()
        require(result is not None, 'DCP input contract blocked by current consumer')
        require(result['axis'] == wanted and result['texts'] == [d['content'] for d in expected['docs']], 'DCP actual source loading')
        observations['dcp_input_load'] = {'table_count': len(result['table_ids']), 'carrier_count': len(result['axis']),
                                          'direct_creator_owner_counts': {k: len(v) for k, v in result['owned'].items()},
                                          'all_unseeded_under_direct_creator_condition': not any(result['owned'].values()),
                                          'observations': receipts}
    return {'status': 'PASS_INPUT_ONLY', 'method': method, 'language': language, 'functions': function_receipts,
            'members_read': sorted(set(touched)), 'observations': observations, 'model_imports': 0, 'selector_executions': 0}
