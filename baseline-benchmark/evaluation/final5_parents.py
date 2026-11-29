"""Read authenticated final native partitions as data, never evaluate main methods."""
import csv
import io
from collections import Counter, defaultdict
from pathlib import Path
from .final5_inputs import put, bound_read
from .final_io import Bindings, read
from .final_vendor.contracts import require, stable, InputError

CORE_DONORS=['msextractor','hierdec','rldec','monoembed']
PET_DONORS=CORE_DONORS+['mo2om','data-centric','magnet']
VIEWS={'mo2om':'Mo2oM-Hard','magnet':'MAGNET-Source','monoembed':'MonoEmbed',
       'msextractor':'MSExtractor','hierdec':'HierDec','rldec':'RLDec','data-centric':'Data-Centric'}


class Capture:
    def __init__(self,b,spec,context):
        self.b=b;self.spec=spec;self.path=b.verify(spec);self.root=self.path.parent
        self.value=read(self.path)
        require(self.value['context']==context,'PARENT_CONTEXT_MISMATCH')
        self.artifacts={r['path']:r for r in self.value['artifacts']}
        require(len(self.artifacts)==len(self.value['artifacts']),'DUPLICATE_CAPTURE_PATH')
        self.refs=[]

    def path_for(self,name):
        require(name in self.artifacts,'UNBOUND_NATIVE_ARTIFACT',name)
        ref=dict(self.artifacts[name],path=str(self.root/name));p=self.b.verify(ref);self.refs.append(ref)
        return p

    def json(self,name):return read(self.path_for(name))
    def text(self,name):return self.path_for(name).read_text(encoding='utf-8-sig')


def normalize(pairs, aliases, ids):
    membership={}
    for alias,label in pairs:
        require(alias in aliases,'NATIVE_ALIAS_UNMAPPED',str(alias))
        u=aliases[alias]
        require(u in ids and u not in membership,'DUPLICATE_OR_UNKNOWN_NATIVE_MEMBER',str(alias))
        require(label is not None and str(label)!='-1','NATIVE_NOISE_UNASSIGNED')
        membership[u]=str(label)
    require(set(membership)==set(ids),'PARENT_NOT_FULL_SOURCE',str(len(membership))+'/'+str(len(ids)))
    return membership


def main_parent(b,row,cell,context,cam,repair,output):
    c=row['context'];method=c['method'];selected=row['selected_execution']
    info=dict(context_id=context['context_id'],cohort=context['cohort'],language=context['language'],project=context['project'],
        method=method,view=VIEWS[method],repetition=c['repeat_id'],scientific_id=c['logical_id'],main_context=c,
        original_state=row['original_state'],selected_execution=selected,repair_revision=row.get('repair_revision'),
        adopted_donor=method in (CORE_DONORS if context['cohort']=='Core20' else PET_DONORS),
        state='HELD',reason=None,baseline_local_scoring=False)
    require(c['arm'] == context['cohort'] and c['language'] == context.get('main_language', context['language'])
            and c['subject'] == context.get('main_subject', context['project']), 'PARENT_CONTEXT_MISMATCH')
    require(info['adopted_donor'], 'INELIGIBLE_PARENT_METHOD')
    axis=bound_read(b,context['axis']);ev=bound_read(b,context['evidence']);ids=set(ev['population_ids'])
    require(len(axis)==len(ids) and {r['id'] for r in axis}==ids and len({r['alias'] for r in axis})==len(axis),
            'PARENT_AXIS_NOT_BIJECTIVE')
    require(all(r['alias'] not in ids or r['alias']==r['id'] for r in axis), 'AMBIGUOUS_NATIVE_ALIAS')
    aliases={r['alias']:r['id'] for r in axis};aliases.update({u:u for u in ids})
    try:
        if method=='monoembed':
            native=bound_read(b,selected['result']);fit=bound_read(b,selected['fit'])
            require(native['context']==c and fit['context']==c,'HOSTED_CONTEXT_MISMATCH')
            ref=dict(cell['axis'],path=str(Path(cam['hosted_contract']['payload_directory'])/cell['axis']['path']))
            nativeaxis=bound_read(b,ref)
            require(native['axis_sha256']==ref['sha256'] and native['fit_sha256']==selected['fit']['sha256'],'HOSTED_AXIS_FIT_MISMATCH')
            require(len(nativeaxis)==len(native['native_assignments'])==len(fit['labels']),'HOSTED_LABEL_COUNT')
            pairs=[]
            for a,v,label in zip(nativeaxis,native['native_assignments'],fit['labels']):
                require(a['ordinal']==v['ordinal'] and a['native_key']==v['native_key'] and label==v['label'],'HOSTED_NATIVE_AXIS_ORDER')
                key=a['native_key'];alias=key.split('.NO_NAME_FOUND_0.',1)[-1]
                pairs.append((alias,label))
            info['native_refs']=[selected['result'],selected['fit'],ref]
            membership=normalize(pairs,aliases,ids)
        else:
            if c['logical_id'] in repair:
                successor=repair[c['logical_id']]
                info.update(repair_revision=successor['selector_revision'],historical_selected_execution=selected,
                            artifact_only_successor=successor)
                selected=dict(kind='artifact_only_v28',attempt=str(Path(successor['capture']['path']).parent),capture=successor['capture'])
                info['selected_execution']=selected
            cap=Capture(b,selected['capture'],c)
            info['capture']=selected['capture'];info['attempt_id']=str(cap.value['attempt'])
            require(cap.value['status']=='COMPLETED','PARENT_NATIVE_OUTCOME',cap.value['status'])
            result=cap.json('result.json');info['native_result']=result
            if 'axis.json' in cap.artifacts:
                actual=cap.json('axis.json');atoms=actual.get('atoms',actual.get('classes'))
                if isinstance(atoms,list) and method in ('hierdec','msextractor','rldec'):
                    require(len(atoms)==len(set(atoms)),'DUPLICATE_CONSUMED_AXIS')
                    require({aliases.get(x,x) for x in atoms}==ids,'PARENT_CONSUMED_AXIS_MISMATCH')
            if method=='hierdec':
                name=result['selected_output'];rows=list(csv.reader(io.StringIO(cap.text(name))))
                number=result['selected_layer'];chosen=[x for x in rows[1:] if x and x[0]=='layer '+str(number)]
                require(len(chosen)==1 and number==len(rows)-2,'HIERDEC_SELECTED_TERMINAL_LAYER')
                require(len(rows[0])==len(chosen[0]),'HIERDEC_ROW_LENGTH')
                pairs=list(zip(rows[0][1:],chosen[0][1:]));info['selection']=dict(layer=number,policy='native terminal layer')
            elif method=='msextractor':
                d=cap.json(result['selected_output']);pairs=[(u,p['name']) for p in d['partitions'] for u in p['classes']]
            elif method=='rldec':
                d=cap.json('decomposition/decomposition.json');pairs=[(u,k) for k,v in d.items() for u in v]
            elif method=='data-centric':
                names=[x for x in cap.artifacts if x.endswith('/microservices.txt')]
                require(len(names)==1,'DCP_SELECTED_OUTPUT_NOT_UNIQUE');pairs=[];label=None
                for line in cap.text(names[0]).splitlines():
                    if line.startswith('cluster: '):label=line[len('cluster: '):]
                    elif line.strip():
                        require(label is not None,'DCP_NO_CLUSTER_HEADER');pairs.append((line.strip(),label))
            elif method=='mo2om':
                import numpy as np
                meta=cap.json('output-preservation-v1/soft-memberships.json')
                require(len(meta['records'])==1,'MULTIPLE_UNSELECTED_SOFT_PARENTS')
                r=meta['records'][0];spec=r['arrays']['combined'];name='output-preservation-v1/'+spec['file']
                p=cap.path_for(name);require(cap.artifacts[name]['sha256']==spec['sha256'],'SOFT_DIGEST_MISMATCH')
                matrix=np.load(p,allow_pickle=False)
                require(list(matrix.shape)==spec['shape'] and np.isfinite(matrix).all(),'INVALID_SOFT_MATRIX')
                require(matrix.shape[0]==len(meta['class_order']),'SOFT_AXIS_LENGTH')
                threshold=r['threshold'];native=cap.json(result['selected_output'])['microservices']
                expected=[np.flatnonzero(v>=threshold).tolist() or [-1] for v in matrix]
                require(expected==native==r['thresholded_memberships'],'SOFT_THRESHOLD_PARITY')
                pairs=list(zip(meta['class_order'],matrix.argmax(axis=1).tolist()))
                info['selection']=dict(policy='first argmax of saved prethreshold combined matrix',threshold=threshold,alpha=r['alpha'],soft=cap.artifacts[name])
            elif method=='magnet':
                # Existing plurality source view: named votes, then unanimous
                # represented nonvoting children. No inferred missing labels.
                groups=list(csv.reader(io.StringIO(cap.text(result['selected_output']))))
                callable_labels={}
                for label,group in enumerate(groups):
                    for u in group:
                        if not u:continue
                        require(u not in callable_labels,'DUPLICATE_MAGNET_NODE');callable_labels[u]=str(label)
                nodeaxis=cap.json('node-axis.json')
                require({n['canonical_id'] for n in nodeaxis}==set(callable_labels),'MAGNET_NATIVE_AXIS')
                owners={n['canonical_id']:n.get('source_owner_id',n['owner_id']) for n in nodeaxis}
                pairs=[];missing=[];votes={}
                for u in sorted(ids):
                    named=[oid for oid,o in ev['operations'].items() if o['owner_id']==u]
                    if any(o not in callable_labels for o in named):missing.append(u);continue
                    labels=[callable_labels[o] for o in named]
                    if labels:
                        counts=Counter(labels);win=min((x for x in counts if counts[x]==max(counts.values())),key=int)
                    else:
                        children={callable_labels[o] for o,p in owners.items() if p==u}
                        if len(children)!=1:missing.append(u);continue
                        win=next(iter(children))
                    pairs.append((u,win));votes[u]=dict(Counter(labels))
                info['projection']=dict(policy='magnet_source_plurality_v1',missing_ids=missing,votes=votes)
                require(not missing,'PARTIAL_MAGNET_SOURCE_NOT_FULL_DONOR',str(len(missing)))
            else:raise ValueError('unsupported parent '+method)
            info['native_refs']=cap.refs
            membership=normalize(pairs,aliases,ids)
            if method not in ('mo2om','magnet'):
                expected=result.get('occupied_groups',result.get('occupied'))
                if expected is not None:require(len(set(membership.values()))==expected,'PARENT_OCCUPIED_K_MISMATCH')
        info.update(state='READY',K=len(set(membership.values())),sizes=sorted(Counter(membership.values()).values(),reverse=True),
            N=len(membership),population_fingerprint=stable(sorted(membership)),membership_fingerprint=stable(membership))
        candidate=dict(main_context=c,selected_execution=info['selected_execution'],view=info['view'],membership=membership)
        info['candidate_id']='final-main/'+stable(candidate)
        dest=Path(output)/'main_parents'/(stable(candidate)+'.json');put(dest,candidate);info['partition']=b.ref(dest)
    except (InputError,ValueError,KeyError,FileNotFoundError) as exc:
        info.update(state='HELD',reason=type(exc).__name__+': '+str(exc))
    return info


