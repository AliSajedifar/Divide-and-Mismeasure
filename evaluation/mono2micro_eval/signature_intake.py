"""Bounded explicit signature extraction from already captured declaration slices."""
import ast
from copy import deepcopy
import hashlib
import io
import re
import tokenize
from .contracts import InputError, require


PYTHON_SIGNATURE_FACT_VERSION = 'python-declaration-signature-fact-v2'


def _python_header(source_slice, expected_name):
    lines = source_slice.splitlines(keepends=True); depth = 0; end = None
    for token in tokenize.generate_tokens(io.StringIO(source_slice).readline):
        if token.type != tokenize.OP: continue
        if token.string in ('(', '[', '{'): depth += 1
        elif token.string in (')', ']', '}'): depth -= 1
        elif token.string == ':' and depth == 0:
            end = token.end; break
    require(end is not None, 'PYTHON_HEADER_NOT_ESTABLISHED')
    header = ''.join(lines[:end[0]-1])+lines[end[0]-1][:end[1]]
    node = ast.parse(header+'\n    pass\n').body[0]
    require(isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name==expected_name, 'PYTHON_DECLARATION_IDENTITY_MISMATCH')
    return header, node


def _python_parameters(node):
    pairs = [(a, 'POSITIONAL_ONLY') for a in node.args.posonlyargs]
    pairs += [(a, 'POSITIONAL_OR_KEYWORD') for a in node.args.args]
    if node.args.vararg: pairs.append((node.args.vararg, 'VAR_POSITIONAL'))
    pairs += [(a, 'KEYWORD_ONLY') for a in node.args.kwonlyargs]
    if node.args.kwarg: pairs.append((node.args.kwarg, 'VAR_KEYWORD'))
    return pairs


def python_signature(source_slice, expected_name, parameters):
    """Read only the header; parameters must be the native source-ordered names."""
    try:
        header, node = _python_header(source_slice, expected_name)
        args = [a for a, _ in _python_parameters(node)]
        require([a.arg for a in args]==list(parameters), 'PYTHON_PARAMETER_IDENTITY_MISMATCH')
        observed = {'header':header, 'parameter_names':[a.arg for a in args],
                    'parameter_types':[ast.get_source_segment(header,a.annotation) if a.annotation else None for a in args],
                    'return_type':ast.get_source_segment(header,node.returns) if node.returns else None}
        if any(a.annotation is None for a in args) or node.returns is None:
            return dict(signature_known=False,signature_issue='PYTHON_EXPLICIT_ANNOTATION_ABSENT',explicit_signature=observed)
        atoms=set()
        for a in args: atoms.update((a.arg,ast.get_source_segment(header,a.annotation)))
        ret=ast.get_source_segment(header,node.returns)
        return dict(signature_known=True,input_atoms=sorted(atoms),output_atoms=[] if ret=='None' else [ret],explicit_signature=observed)
    except (SyntaxError, tokenize.TokenError, IndentationError) as exc:
        return dict(signature_known=False,signature_issue='PYTHON_CAPTURED_HEADER_UNREADABLE',detail=str(exc))
    except InputError as exc:
        return dict(signature_known=False,signature_error=exc.record(),signature_issue=exc.reason)


def python_signature_fact(op, fact, *, source_file, source_bytes, entities, executables):
    """Assemble a successor from authenticated native records and captured bytes.

    The caller authenticates the native bundle and selects the existing roster.
    Native lexical ownership is checked against that bundle, not inferred from
    a header. Evaluation MODULE ownership is checked separately. No body parse,
    receiver inference, annotation evaluation or selection change occurs here.
    """
    oid = op.get('id')
    require(isinstance(oid, str) and fact.get('id')==oid and oid in entities and oid in executables,
            'PYTHON_OPERATION_IDENTITY_MISMATCH')
    entity, detail = entities[oid], executables[oid]
    fid = source_file.get('id')
    require(entity.get('id')==oid and detail.get('entity_id')==oid and entity.get('kind')=='EXECUTABLE'
            and entity.get('file_id')==fid, 'PYTHON_NATIVE_DECLARATION_MISMATCH', oid)
    require(entity.get('name')==op.get('name')==fact.get('source_name'), 'PYTHON_DECLARATION_IDENTITY_MISMATCH', oid)
    require(entity.get('native_kind')==fact.get('native_kind') and entity.get('availability')==fact.get('origin'),
            'PYTHON_DECLARATION_PROVENANCE_MISMATCH', oid)
    require(isinstance(source_bytes, bytes) and hashlib.sha256(source_bytes).hexdigest()==source_file.get('sha256')==fact.get('source_sha256')
            and source_file.get('path')==fact.get('source_path'), 'PYTHON_SOURCE_IDENTITY_MISMATCH', oid)
    span = entity.get('span')
    require(isinstance(span,list) and len(span)==2 and all(type(n) is int for n in span)
            and 0<=span[0]<span[1]<=len(source_bytes) and span==fact.get('source_span'), 'PYTHON_DECLARATION_SPAN_MISMATCH', oid)
    owner_id = entity.get('owner_id'); owner = entities.get(owner_id,{})
    require(owner_id==detail.get('owner_id')==fact.get('owner_id') and owner.get('id')==owner_id
            and owner.get('file_id')==fid and owner.get('kind') in ('MODULE','TYPE','EXECUTABLE'), 'PYTHON_LEXICAL_OWNER_MISMATCH', oid)
    owner_span = owner.get('span',[])
    require(len(owner_span)==2 and owner_span[0]<=span[0] and span[1]<=owner_span[1], 'PYTHON_LEXICAL_OWNER_SPAN_MISMATCH', oid)
    module_id = op.get('owner_id'); module = entities.get(module_id,{})
    require(module.get('id')==module_id and module.get('kind')=='MODULE' and module.get('file_id')==fid
            and module.get('span')==[0,len(source_bytes)], 'PYTHON_EVALUATION_MODULE_MISMATCH', oid)
    pids = detail.get('parameter_ids')
    require(isinstance(pids,list) and all(isinstance(p,str) for p in pids) and len(pids)==len(set(pids))
            and pids==fact.get('parameter_ids') and all(p in entities for p in pids), 'PYTHON_PARAMETER_IDENTITY_MISMATCH', oid)
    parameters = [entities[p] for p in pids]
    require(parameters==fact.get('parameters'), 'PYTHON_PARAMETER_NATIVE_RECORD_MISMATCH', oid)
    owned = sorted((p for p in entities.values() if p.get('kind')=='PARAMETER' and p.get('owner_id')==oid), key=lambda p:p['span'])
    require([p['id'] for p in owned]==pids, 'PYTHON_PARAMETER_ORDER_OR_MEMBERSHIP_MISMATCH', oid)
    require(all(p.get('id')==pid and p.get('kind')=='PARAMETER' and p.get('file_id')==fid and p.get('owner_id')==oid
                for pid,p in zip(pids,parameters)), 'PYTHON_PARAMETER_OWNER_MISMATCH', oid)
    # Native Python byte coordinates are UTF-8. Slice at the native full span.
    text = source_bytes[span[0]:span[1]].decode('utf-8')
    signature = python_signature(text, entity['name'], [p['name'] for p in parameters])
    require(not signature.get('signature_error') and 'explicit_signature' in signature, 'PYTHON_SIGNATURE_HEADER_REJECTED', oid)
    header, node = _python_header(text,entity['name']); pairs = _python_parameters(node)
    header_bytes = header.encode('utf-8')
    starts = [0]+[m.end() for m in re.finditer(rb'\r\n|\r|\n',header_bytes)]
    def original_span(n):
        return [span[0]+starts[n.lineno-1]+n.col_offset,span[0]+starts[n.end_lineno-1]+n.end_col_offset]
    ordered = []
    for parameter,(arg,kind),typ in zip(parameters,pairs,signature['explicit_signature']['parameter_types']):
        require(parameter['name']==arg.arg and parameter.get('parameter_kind')==kind and parameter.get('span')==original_span(arg),
                'PYTHON_PARAMETER_ANCHOR_MISMATCH', parameter['id'])
        ordered.append(dict(id=parameter['id'],name=arg.arg,kind=kind,span=parameter['span'],type=typ,
                            annotation_span=original_span(arg.annotation) if arg.annotation is not None else None))
    result = deepcopy(fact)
    result.update(signature=signature,partial_explicit_facts=deepcopy(signature['explicit_signature']),
                  signature_fact_version=PYTHON_SIGNATURE_FACT_VERSION,
                  signature_identity=dict(operation_id=oid,file_id=fid,source_sha256=source_file['sha256'],declaration_span=span,
                      native_lexical_owner_id=owner_id,evaluation_module_owner_id=module_id,parameters=ordered,
                      return_annotation=signature['explicit_signature']['return_type'],return_annotation_span=original_span(node.returns) if node.returns is not None else None))
    return result


def explicit_js_signature(detail, parameter_entities):
    """Use explicit structured atoms; zero-argument constructors are known empty.

    JS return absence is unknown. Exact source headers remain evidence for the
    owner when the current producer omits structured annotation semantics.
    """
    require(detail.get('implicit') is False and isinstance(detail.get('parameter_ids'),list), 'INVALID_JS_SIGNATURE_DETAIL')
    args = detail['parameter_ids']; inputs=set()
    for pid in args:
        require(pid in parameter_entities, 'JS_PARAMETER_IDENTITY_NOT_AVAILABLE', pid)
        p=parameter_entities[pid]
        require(p.get('owner_id')==detail['entity_id'], 'JS_PARAMETER_OWNER_MISMATCH',pid)
        typ=p.get('declared_type_syntax')
        if not isinstance(typ,str) or not typ.strip():
            return dict(signature_known=False,signature_issue='JS_EXPLICIT_PARAMETER_TYPE_NOT_REPRESENTED')
        inputs.add(typ)
        if p.get('name_status')=='EXPLICIT': inputs.add(p['name'])
    if detail.get('executable_kind')=='CONSTRUCTOR': outputs=[]
    else:
        ret=detail.get('return_type_syntax')
        if not isinstance(ret,str) or not ret.strip():
            return dict(signature_known=False,signature_issue='JS_EXPLICIT_RETURN_TYPE_NOT_REPRESENTED')
        outputs=[] if ret=='void' else [ret]
    return dict(signature_known=True,input_atoms=sorted(inputs),output_atoms=outputs)
