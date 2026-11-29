"""Bounded first-party source policy over authenticated saved facts; no parser."""
from copy import deepcopy
from pathlib import PurePosixPath
import hashlib

POLICY='FIRST_PARTY_PRODUCTION_SOURCE_V29'

def decide(path, text, peers):
    """Return a proved exclusion or retain. Peers are authenticated source texts."""
    p=PurePosixPath(path);name=p.name.lower(); parts=p.parts
    reason=None; witnesses=[path]
    if '.vscode' in parts and any(x in text for x in ('configurations','editor.','mocha.files','prettier.')):
        reason='EDITOR_CONFIGURATION'
    elif name.startswith('.eslintrc') and any(x in text for x in ('eslint','env','rules','extends')):reason='LINT_CONFIGURATION'
    elif name=='babel.config.js' and ('presets' in text or 'plugins' in text):reason='BUILD_BABEL_CONFIGURATION'
    elif 'webpack' in parts and 'webpack' in text.lower():reason='BUILD_WEBPACK_CONFIGURATION'
    elif name=='gruntfile.js' and 'grunt.registerTask' in text:reason='BUILD_GRUNT_CONFIGURATION'
    elif name in ('prettier.config.js','.prettierrc.js') and ('module.exports' in text):reason='FORMATTER_CONFIGURATION'
    elif '.github' in parts and (path.endswith('.py') or 'workflows' in parts):reason='CI_TOOLING_DECLARED_DIRECTORY'
    elif path.startswith('docs/') and any(('sphinx' in t.lower() or 'mkdocs' in t.lower()) for n,t in peers.items() if n.startswith('docs/') and n.endswith(('conf.py','main.py','hooks.py','check_mkdocs_config.py','__init__.py'))):
        reason='DOCUMENTATION_BUILD_PACKAGE';witnesses += [n for n,t in peers.items() if n.startswith('docs/') and ('sphinx' in t.lower() or 'mkdocs' in t.lower())][:3]
    elif path.startswith('themes/default/bootstrap/'):
        package=peers.get('themes/default/bootstrap/package.json','')
        if '"name": "bootstrap"' in package and ('Bootstrap' in text or '/grunt/' in path or '/less/' in path):
            reason='VENDORED_BOOTSTRAP_OR_ITS_BUILD_TOOLING';witnesses.append('themes/default/bootstrap/package.json')
    elif path in ('themes/default/js/script.js','themes/default/js/script.min.js'):
        recipe=peers.get('themes/default/Gruntfile.js','')
        if all(x in recipe for x in ["dest: './js/script.js'","src: './js/script.js'","dest: './js/script.min.js'","'./js/theme.js'"]):
            reason='GENERATED_CONCAT_OR_MINIFIED_DUPLICATE';witnesses.append('themes/default/Gruntfile.js')
    elif 'eslint-config-obojobo' in parts and 'eslint-config-obojobo' in peers.get(str(p.parent/'package.json'),''):
        reason='DECLARED_LINT_PACKAGE';witnesses.append(str(p.parent/'package.json'))
    return dict(admitted=reason is None,rule=reason or 'RETAIN_EXISTING_PRODUCTION_CONTRACT',
                evidence=[dict(path=n,sha256=hashlib.sha256(peers[n].encode()).hexdigest()) for n in dict.fromkeys(witnesses) if n in peers])

class ScopedNative:
    """Existing JS writer and independent verifier consume the same explicit role overlay."""
    def __init__(self,native,excluded):
        self.native=native;self.excluded=set(excluded)
        self.binding={**native.binding,'production_scope':dict(policy=POLICY,excluded_file_ids=sorted(excluded))}
    def __getattr__(self,k):return getattr(self.native,k)
    def rows(self,family):
        for r in self.native.rows(family):
            if family=='source_files' and r['id'] in self.excluded:r={**r,'source_set_role':'NON_PRODUCTION'}
            yield r
    def table(self,family,key='id'):return {r[key]:r for r in self.rows(family)}

def python_scope(raw,excluded):
    # Do not change raw.bundle or source bytes. Only writer-side role selection changes.
    import copy
    scoped=copy.copy(raw);scoped.files={k:({**v,'role':'CONTEXT'} if k in excluded else v) for k,v in raw.files.items()}
    scoped.binding={**(raw.binding or {}),'production_scope':dict(policy=POLICY,excluded_file_ids=sorted(excluded))}
    return scoped
