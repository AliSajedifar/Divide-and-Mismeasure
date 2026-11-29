"""Small content-bound dependencies at preparation and subject-score boundaries."""
import json
from pathlib import Path
from common.io import ROOT, digest, read_json
from evaluation.readers.support import sha256
from evaluation import contracts as c


class FileDigests:
    """Invocation-local memoization, never a persistent mtime cache."""
    def __init__(self): self.cache = {}

    def file(self, path):
        path = str(Path(path).resolve())
        if path not in self.cache:
            try: value = dict(path=path, state='PRESENT', sha256=sha256(path))
            except FileNotFoundError: value = dict(path=path, state='ABSENT')
            self.cache[path] = value
        return self.cache[path]


def reader_recipe(language):
    files = ['evaluation/prepare.py', 'evaluation/contracts.py', 'evaluation/dependencies.py',
             'evaluation/readers/support.py', f'evaluation/readers/{language}_operations.py',
             'evaluation/reporting.py', 'common/io.py']
    return dict(recipe_id='content_bound_operation_reader_v1',
                files={p: sha256(ROOT/p) for p in files},
                operation_scope_id='source_named_declared_v1',
                tokenizer_id='monoembed_simple_name_case_preserving_v1',
                signature_policy='java_written_final_varargs_v1' if language=='java' else 'native_signature_atoms_v1')


def preparation_dependencies(subject, files=None):
    files = files or FileDigests()
    return dict(input=files.file(subject['input_path']), manifest=files.file(subject['manifest_path']),
                identities={k:subject[k] for k in ('input_id','population_id','artifact_set_id','entity_unit')},
                native_selection=subject.get('native_selection'), recipe=reader_recipe(subject['language']))


def validate_prepared(record, subject):
    data=read_json(subject['input_path']); manifest=read_json(subject['manifest_path'])
    c.saved_input(data,subject,manifest)
    c.require(sha256(subject['input_path'])==manifest['input_sha256'],'INPUT_FILE_HASH')
    path=Path(record['view_path']); view=read_json(path)
    c.identity(view,'view_id'); c.require(view['view_id']==record['view_id'],'PREPARED_INDEX_BINDING')
    op_path=path.with_name('operations.jsonl')
    c.require(sha256(op_path)==view['operations_sha256'],'OPERATION_SIDECAR_HASH')
    with op_path.open(encoding='utf-8') as f: ops=[json.loads(s) for s in f if s.strip()]
    c.operation_view(view,ops,data)
    return view


def prepared_reusable(record, subject, dependencies=None):
    if not record or record.get('status')!='prepared': return False
    dependencies=dependencies or preparation_dependencies(subject)
    if record.get('reuse_dependencies')!=dependencies: return False
    try: validate_prepared(record,subject)
    except (FileNotFoundError,json.JSONDecodeError,UnicodeError,KeyError,TypeError,c.InvalidEvidence): return False
    return True


