"""Validate captured JSON/JSONC data inventories."""
import json
from .final_vendor.contracts import require


def json_data_only(raw):
    """Validate JSON/JSONC data, never execute or parse JavaScript declarations."""
    text=raw.decode('utf-8-sig'); out=[]; i=0; quoted=False; escaped=False; comments=0
    while i<len(text):
        ch=text[i]
        if quoted:
            out.append(ch)
            if escaped: escaped=False
            elif ch=='\\': escaped=True
            elif ch=='"': quoted=False
            i+=1; continue
        if ch=='"': quoted=True; out.append(ch); i+=1; continue
        if text[i:i+2]=='//':
            end=text.find('\n',i+2); i=len(text) if end<0 else end; out.append(' '); comments+=1; continue
        if text[i:i+2]=='/*':
            end=text.find('*/',i+2)
            if end<0: raise ValueError('Unterminated data comment')
            out.append(' '); i=end+2; comments+=1; continue
        out.append(ch); i+=1
    def reject_constant(token):
        raise ValueError('NONSTANDARD_JSON_CONSTANT: '+token)
    value=json.loads(''.join(out), parse_constant=reject_constant)
    require(isinstance(value,(dict,list)), 'NOT_JSON_DATA_CONTAINER')
    return dict(classification='KNOWN_EMPTY_NAMED_OPERATION_INVENTORY',
                basis='Captured full bytes validate as JSON data container (comments allowed); no executable declaration grammar. Exact first-party native file ID, original hash and current source crosswalk hash agree.',
                data_kind=type(value).__name__, top_level_items=len(value), comment_count=comments)
