"""Fresh implementation/dependency and post-verification publication guards."""
import importlib.metadata
import platform
import shutil
import stat
import sys
from pathlib import Path
from ..core.stopwords import stopword_identity
from ..resources import logical_name
from .policy import REPO,canonical,check,identity,read,sha
from .package import members
from ..core.producer_snapshot import runtime_identity

def implementation_identity(dependencies):
    here=Path(__file__).parent
    paths=list(here.glob('*.py'))+[here.parent/'core'/n for n in ('text.py','stopwords.py','serialization.py','contracts.py','producer_snapshot.py')]+[REPO/'configs/javascript-method-registry.json']
    result={'source_files':{str(p.resolve()):identity(p) for p in sorted(paths)},'external_dependencies':{str(Path(p).resolve()):identity(p) for p in sorted(dependencies)},'runtime':{'executable':sys.executable,'executable_identity':identity(sys.executable),'python':sys.version,'implementation':platform.python_implementation(),'libraries':{n:importlib.metadata.version(n) for n in ('numpy','pyarrow','pandas','ijson')}},'version':'1.0.0'}
    result['english_stopwords'] = stopword_identity()
    result['runtime_bytes']=runtime_identity()
    return {**result,'identity':sha(canonical(result))}

def freeze(dependencies,destination):
    binding=implementation_identity(dependencies);root=Path(destination)/binding['identity'];root.mkdir(parents=True,exist_ok=True)
    for path,expected in binding['source_files'].items():
        source=Path(path);target=root/logical_name(source);target.parent.mkdir(parents=True,exist_ok=True)
        if not target.exists():shutil.copyfile(source,target)
        check(identity(target)==expected,'implementation snapshot mismatch')
    (root/'binding.json').write_bytes(canonical(binding));return binding

def final_guard(root,receipt,implementation,dependencies):
    root=Path(root);check(implementation_identity(dependencies)==implementation,'publication dependency changed')
    check(identity(root/'manifest.json')==receipt['manifest'],'manifest changed after verification')
    check(read(root/'verification-receipt.json')==receipt,'receipt changed after verification')
    check(members(root)==read(root/'manifest.json')['members'],'payload/membership changed after verification')
    expected_names=set(read(root/'manifest.json')['members'])|{'manifest.json','verification-receipt.json'}
    actual=set()
    for p in [root,*root.rglob('*')]:
        mode=p.lstat();check(not p.is_symlink() and not(getattr(mode,'st_file_attributes',0)&0x400),'publication linked/reparse member');check(p.resolve().is_relative_to(root.resolve()),'publication path escapes package');check(stat.S_ISREG(mode.st_mode) or stat.S_ISDIR(mode.st_mode),'publication nonregular member')
        if p.is_file():actual.add(p.relative_to(root).as_posix())
    check(actual==expected_names,'publication unexpected terminal member')

def dependencies(evidence,intake):
    evidence=Path(evidence).resolve();intake=Path(intake).resolve();paths=[evidence/'DEPENDENCY_SOURCE_READS.json',evidence/'DECENT_EVIDENCE_CHECK.json',intake/'INPUT_AND_READSET.json',intake/'LOCAL_INDEX_RESTART_BINDINGS.json']
    wanted={'package/lib/schema.js','package/lib/model.js','package/lib/utils.js','package/lib/mongoose.js','package/lib/index.js','package/lib/helpers/pluralize.js','package/lib/helpers/schema/addAutoId.js','package/lib/schema/documentarray.js','package/lib/schema/documentArray.js','package/index.js','package/lib/slug-generator.js','package/lib/migration.js','package/package.json'}
    for archive in read(evidence/'DEPENDENCY_SOURCE_READS.json'):
        paths.append(Path(archive['lock_path']));check(identity(archive['lock_path'])['sha256']==archive['lock_sha256'],'framework lock changed')
        for item in archive['members']:
            p=Path(item['path']);rel=p.relative_to(evidence/'dependency-source'/(archive['name']+'-'+archive['version'])).as_posix()
            if rel in wanted:
                check(identity(p)=={k:item[k] for k in ('bytes','sha256')},'pinned framework source changed');paths.append(p)
    for doc in read(evidence/'DECENT_EVIDENCE_CHECK.json')['docs']:
        p=Path(doc['local_path']);check(identity(p)['sha256']==doc['fresh_sha256'],'pinned documentation changed');paths.append(p)
    return sorted(set(paths))
