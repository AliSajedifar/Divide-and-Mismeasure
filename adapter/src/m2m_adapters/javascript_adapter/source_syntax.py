"""Bounded inert source syntax decoder. Never imports or executes JavaScript.

Not a JavaScript Parser invocation: lexical balanced literals for the explicitly
selected schema declarations only. Opaque expressions retain exact source text.
"""
import ast
import re
from .policy import check, sha

TOKEN=re.compile(r'(?P<space>\s+)|(?P<comment>//[^\n]*|/\*[\s\S]*?\*/)|(?P<string>"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`)|(?P<identifier>[$A-Za-z_][$\w]*)|(?P<number>\d+(?:\.\d+)?)|(?P<symbol>.)',re.S)

def tokens(text):
    return [(m.lastgroup,m.group(),m.start(),m.end()) for m in TOKEN.finditer(text) if m.lastgroup not in ('space','comment')]

def end(tokens,start):
    opening=tokens[start][1]; close={'(':')','[':']','{':'}'}[opening]; depth=1; i=start+1
    while i<len(tokens):
        if tokens[i][1]==opening: depth+=1
        if tokens[i][1]==close:
            depth-=1
            if depth==0:return i
        i+=1
    raise ValueError('unbalanced source literal')

def split(ts):
    result=[]; start=0; i=0
    while i<len(ts):
        if ts[i][1] in ('(','[','{'):i=end(ts,i)+1;continue
        if ts[i][1]==',':
            if i>start:result.append(ts[start:i])
            start=i+1
        i+=1
    if start<len(ts):result.append(ts[start:])
    return result

def value(ts,text):
    check(bool(ts),'empty literal')
    if len(ts)==1:
        kind,raw,a,b=ts[0]
        if kind=='string':
            if raw.startswith('`'):
                return {'template':raw[1:-1]} if '${' in raw else raw[1:-1]
            return ast.literal_eval(raw)
        if kind=='number':return float(raw) if '.' in raw else int(raw)
        if raw in ('true','false','null'):return {'true':True,'false':False,'null':None}[raw]
    if ts[0][1]=='{' and end(ts,0)==len(ts)-1:
        pairs=[]
        for prop in split(ts[1:-1]):
            check(len(prop)>=3 and prop[1][1]==':','nonliteral object property')
            key=ast.literal_eval(prop[0][1]) if prop[0][0]=='string' else prop[0][1]
            check(key not in [p['key'] for p in pairs],'duplicate source literal key')
            pairs.append({'key':key,'value':value(prop[2:],text),'start':prop[0][2],'end':prop[-1][3]})
        return {'object':pairs,'start':ts[0][2],'end':ts[-1][3]}
    if ts[0][1]=='[' and end(ts,0)==len(ts)-1:return {'array':[value(x,text) for x in split(ts[1:-1])],'start':ts[0][2],'end':ts[-1][3]}
    return {'expression':text[ts[0][2]:ts[-1][3]],'start':ts[0][2],'end':ts[-1][3]}

def plain(node):
    if isinstance(node,dict):
        if 'object' in node:return {p['key']:plain(p['value']) for p in node['object']}
        if 'array' in node:return [plain(x) for x in node['array']]
        return {'expression':node['expression']} if 'expression' in node else node
    return node

def calls(text,names,window=None):
    ts=tokens(text); result=[]
    for i,t in enumerate(ts):
        if t[0]!='identifier' or t[1] not in names or i+1>=len(ts) or ts[i+1][1]!='(':continue
        if window and not(window[0]<=t[2]<window[1]):continue
        closing=end(ts,i+1)
        result.append({'name':t[1],'args':[value(x,text) for x in split(ts[i+2:closing])],'start':t[2],'end':ts[closing][3],'token_index':i})
    return result

def up_window(text):
    ts=tokens(text)
    for i in range(len(ts)-3):
        if [x[1] for x in ts[i:i+4]]==['exports','.','up','=']:
            j=next(j for j in range(i+4,len(ts)) if ts[j][1]=='{');return ts[j][2],ts[end(ts,j)][3]
    raise ValueError('missing exports.up')

def witness(native,path,start,end_offset):
    fid,raw=native.by_path(path); text=raw.decode(); a=len(text[:start].encode());b=len(text[:end_offset].encode())
    meta=native.source_meta[fid]; original=next(f for f in meta['files'] if f['role']=='original'); bom=original['bytes']-len(raw)
    pointer=native.db.execute('SELECT pointer FROM records WHERE family=? AND id=?',('source_files',fid)).fetchone()[0] if hasattr(native,'db') else None
    return {'file_id':fid,'path':path,'source_pointer':pointer, 'canonical_sha256':sha(raw),'start_utf8_byte':a,'end_utf8_byte':b,'start_original_byte':a+bom,'end_original_byte':b+bom,'slice_sha256':sha(raw[a:b]),'exact_source':text[start:end_offset]}

def model_declarations(native):
    """Decode literal schema objects and explicit model calls, no defaults."""
    rows=[]
    for meta in sorted(native.source_meta.values(),key=lambda f:f['path'].encode()):
        path=meta['path']
        allowed=path.startswith('server/models/') if native.short=='mern' else path.startswith(('backend/src/models/coreModels/','backend/src/models/appModels/'))
        if not allowed or not path.endswith('.js'):continue
        text=native.source(meta['id']).decode(); ts=tokens(text); schemas={}
        for call in calls(text,{'Schema'}):
            i=call['token_index']; j=i-1
            while j>=0 and ts[j][1] not in ('=',';'):j-=1
            check(j>0 and ts[j][1]=='=','unbound Schema construction'); variable=ts[j-1][1]
            check(len(call['args']) in (1,2) and 'object' in call['args'][0],'nonliteral Schema definition')
            check(variable not in schemas,'schema variable collision');schemas[variable]=call
        for call in calls(text,{'model'}):
            check(len(call['args']) in (2,3),'unsupported model registration arity'); name=call['args'][0]; ref=call['args'][1]
            check(isinstance(name,str) and isinstance(ref,dict) and ref.get('expression') in schemas,'unbound model schema')
            schema=schemas[ref['expression']]
            rows.append({'name':name,'variable':ref['expression'],'schema':schema['args'][0],'options':schema['args'][1] if len(schema['args'])>1 else None,'collection':call['args'][2] if len(call['args'])>2 else None,'schemas':schemas,'path':path,'registration':witness(native,path,call['start'],call['end']),'schema_witness':witness(native,path,schema['start'],schema['end'])})
    check(len({x['name'] for x in rows})==len(rows),'duplicate registered model identity')
    return rows
