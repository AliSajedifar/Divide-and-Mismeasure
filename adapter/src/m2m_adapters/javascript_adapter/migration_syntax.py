"""Neutral migration call/literal decoding, no effective schema state."""
import re
from pathlib import PurePosixPath
from .source_syntax import calls,tokens,up_window,plain,witness
from .policy import check

DIRECTORIES=('packages/app/obojobo-express/server/migrations','packages/app/obojobo-repository/server/migrations','packages/obonode/obojobo-sections-assessment/migrations')
API={'createTable','dropTable','renameTable','addColumn','removeColumn','renameColumn','changeColumn','addIndex','removeIndex','runSql'}

def decoded_migrations(native):
    paths=[m['path'] for m in native.source_meta.values() if str(PurePosixPath(m['path']).parent) in DIRECTORIES and m['path'].endswith('.js')]
    check(len(paths)==len({PurePosixPath(p).name for p in paths}),'migration basename collision')
    paths.sort(key=lambda p:PurePosixPath(p).name.encode());result=[]
    for path in paths:
        _,raw=native.by_path(path); text=raw.decode();window=up_window(text); ts=tokens(text)
        # Every direct db member call in UP must belong to the supported set.
        for i,t in enumerate(ts[:-3]):
            if window[0]<=t[2]<window[1] and [x[1] for x in ts[i:i+2]]==['db','.']:
                check(ts[i+2][1] in API,'unsupported db API '+ts[i+2][1])
        records=calls(text,API,window)
        if not records:
            # Exactly bounded data-only helper route; preserve the entire file.
            helper_calls=calls(text,API)
            check(bool(helper_calls),'unclassified empty UP migration')
            check(all(c['name']=='runSql' for c in helper_calls),'schema operation hidden in helper')
            sql_templates=[t[1][1:-1].lstrip() for t in ts if t[0]=='string' and t[1].startswith('`') and re.match(r'\s*(SELECT|UPDATE)\b',t[1][1:-1],re.I)]
            check(len(sql_templates)==2 and 'processAttemptRecords' in text and 'selectAttemptRecords' in text,'unclassified helper data flow')
            records=[{'name':'dataOnlyHelper','args':[],'start':0,'end':len(text)}]
        decoded=[]
        for c in records:
            args=[plain(a) for a in c['args']]
            if c['name']=='runSql' and not isinstance(args[0],str):
                check(args[0].get('expression')=='updates','dynamic SQL not bounded')
                pushes=calls(text,{'push'},window); templates=[p['args'][0].get('template') for p in pushes if len(p['args'])==1 and isinstance(p['args'][0],dict) and 'template' in p['args'][0]]
                check(len(templates)==1 and re.match(r'\s*UPDATE\b',templates[0],re.I) and not re.search(r'\b(CREATE|ALTER|DROP|TRUNCATE)\b',templates[0],re.I),'dynamic schema SQL forbidden')
                args=[{'bounded_dynamic_dml_template':templates[0],'expression':'updates','scope':'data values only; no SQL execution or injection safety assertion'}]
            decoded.append({'api':c['name'],'args':args,'provenance':witness(native,path,c['start'],c['end'])})
        result.append({'path':path,'file':witness(native,path,0,len(text)),'calls':decoded,'up_witness':witness(native,path,*window),'source_hazards':['Promise callback does not return final addColumn; logical declarations only, completion not asserted'] if '20220103195724' in path else []})
    return result


def sql_statements(sql):
    clean=re.sub(r'--[^\n]*','',sql).strip()
    if re.match(r'CREATE\s+OR\s+REPLACE\s+FUNCTION\b',clean,re.I):return [clean]
    # Selected SQL has single quoted literals without embedded semicolons.
    statements=[]; start=0; quoted=False;i=0
    while i<len(clean):
        if clean[i]=="'":
            if quoted and i+1<len(clean) and clean[i+1]=="'":i+=2;continue
            quoted=not quoted
        elif clean[i]==';' and not quoted:
            if clean[start:i].strip():statements.append(clean[start:i].strip())
            start=i+1
        i+=1
    check(not quoted,'unterminated SQL literal')
    if clean[start:].strip():statements.append(clean[start:].strip())
    return statements
