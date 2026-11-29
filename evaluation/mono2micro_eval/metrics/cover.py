"""Pure arithmetic for the explicitly selected native-cover profile."""
from collections import Counter, defaultdict
from itertools import combinations
from math import fsum, log1p
from ..contracts import outcome, require
from .cohesion import tokens, jaccard, choose
from ..supplementary import cover_ned


def result(value, support=None, convention=None):
    return dict(outcome(value=value,support=support),is_convention=convention is not None,convention_code=convention)


def nonvalue(reason,status='UNAVAILABLE',support=None):
    return dict(outcome(status,reason,support=support),is_convention=False,convention_code=None)


def cover_groups(membership):
    groups=defaultdict(set)
    for entity,services in membership.items():
        require(isinstance(services,(set,frozenset,list,tuple)) and all(isinstance(s,str) for s in services),'INVALID_COVER_MEMBERSHIP')
        for service in set(services): groups[service].add(entity)
    return dict(sorted(groups.items()))


def structural_cover(membership, edges, graph_known=True):
    if not graph_known:return {k:nonvalue('CALL_GRAPH_NOT_AVAILABLE') for k in ('SM','ICP','IFN')}
    groups=cover_groups(membership);sizes={s:len(es) for s,es in groups.items()};k=len(groups)
    if not k:return {f:nonvalue('NO_ASSIGNED_OPERATIONS','UNDEFINED') for f in ('SM','ICP','IFN')}
    members={e:set(ss) for e,ss in membership.items() if ss}
    h=Counter();g=defaultdict(list);providers={s:set() for s in groups}
    seen=set();original_weights=[];excluded_weights=[];diagonal=0;excluded_count=0;callsite_mass=0;excluded_mass=0
    for u,v,count in edges:
        require(type(count) is int and count>0 and (u,v) not in seen,'INVALID_OPERATION_PAIR_COUNT')
        seen.add((u,v))
        if u==v:diagonal+=count;continue
        weight=log1p(count)
        if u not in members or v not in members:
            excluded_count+=1;excluded_mass+=count;excluded_weights.append(weight);continue
        original_weights.append(weight);callsite_mass+=count
        for i in sorted(members[u]):
            for j in sorted(members[v]):
                h[i,j]+=1;g[i,j].append(weight)
                if i!=j:providers[j].add(v)
    blocks={key:fsum(values) for key,values in g.items()}
    intra=fsum(h[i,i]/(sizes[i]*sizes[i]) for i in sizes)/k
    cross=fsum(n/(sizes[i]*sizes[j]) for (i,j),n in h.items() if i!=j)/(k*(k-1)) if k>1 else None
    total=fsum(blocks.values());boundary=fsum(w for (i,j),w in blocks.items() if i!=j)
    support={'K_op':k,'operation_sizes':sizes,'operation_membership_mass':sum(sizes.values()),
             'unique_assigned_operations':len(members),'original_distinct_pair_count':len(original_weights),
             'original_callsite_mass':callsite_mass,'original_log1p_weight':fsum(original_weights),
             'expanded_incidence_count':sum(h.values()),'expanded_incidence_weight':total,'boundary_incidence_weight':boundary,
             'excluded_abstention_pair_count':excluded_count,'excluded_abstention_callsite_mass':excluded_mass,
             'excluded_abstention_log1p_weight':fsum(excluded_weights),'excluded_source_diagonal_callsite_mass':diagonal,
             'incidence_blocks':[{'source_service':i,'target_service':j,'positive_pairs':h[i,j],'log1p_weight':blocks.get((i,j),0)} for i,j in sorted(blocks)],
             'intra_density_mean':intra,'ordered_cross_density_mean':cross,
             'provider_counts':{s:len(v) for s,v in providers.items()},'provider_incidence_count':sum(map(len,providers.values()))}
    return {'SM':result(intra-cross if k>1 else 0.0,support,'SINGLE_SERVICE_ZERO_BASELINE' if k==1 else None),
            'ICP':result(boundary/total if total else 0.0,support,'ZERO_INCLUDED_INCIDENCE_WEIGHT' if not total else None),
            'IFN':result(sum(map(len,providers.values()))/k,support)}


def operation_cache(operations):
    cache={}
    for oid,op in operations.items():
        item={'operation':op}
        if isinstance(op.get('name'),str) and op['name'].strip() and not op.get('name_error'):
            item['tokens']=tokens(op['name'])
        if op.get('signature_known') is True and not op.get('signature_error'):
            item['signature']=(frozenset(op['input_atoms']),frozenset(op['output_atoms']))
        cache[oid]=item
    return cache


def cohesion_cover(membership, cache, signature=False, service_cache=None):
    groups=cover_groups(membership)
    if not groups:return nonvalue('NO_ASSIGNED_OPERATIONS','UNDEFINED')
    key='signature' if signature else 'tokens';contributions={};pair_counts={};empty_counts={}
    service_cache={} if service_cache is None else service_cache
    for service,ids in groups.items():
        evidence=Counter();empty=0
        for oid in sorted(ids):
            require(oid in cache,'OPERATION_EVIDENCE_NOT_AVAILABLE',oid,'UNAVAILABLE')
            item=cache[oid];op=item['operation']
            if op.get('inventory_error'):return nonvalue(op['inventory_error']['reason_code'],op['inventory_error']['status'])
            if op.get('inventory_known') is not True:return nonvalue('OPERATION_INVENTORY_NOT_AVAILABLE')
            issue=op.get('signature_error' if signature else 'name_error')
            if issue:return nonvalue(issue['reason_code'],issue['status'],{'operation_id':oid})
            if key not in item:return nonvalue('SIGNATURE_NOT_AVAILABLE' if signature else 'SIMPLE_NAME_NOT_AVAILABLE',support={'operation_id':oid})
            value=item[key];evidence[value]+=1
            if not signature and not value:empty+=1
        count=choose(len(ids));pair_counts[service]=count;empty_counts[service]=empty
        cache_key=(key,frozenset(ids))
        if cache_key not in service_cache:
            def terms():
                for multiplicity in evidence.values():yield choose(multiplicity)
                for (a,na),(b,nb) in combinations(evidence.items(),2):
                    similarity=(jaccard(a[0],b[0])+jaccard(a[1],b[1]))/2 if signature else jaccard(a,b)
                    yield na*nb*similarity
            service_cache[cache_key]=fsum(terms())/count if count else 1.0
        contributions[service]=service_cache[cache_key]
    pairs=sum(pair_counts.values());lexical_pairs=pairs-sum(choose(n) for n in empty_counts.values())
    support={'unique_assigned_operations':len({e for ids in groups.values() for e in ids}),
             'operation_membership_mass':sum(map(len,groups.values())), 'K_op':len(groups),
             'operation_sizes':{s:len(es) for s,es in groups.items()},'service_pair_counts':pair_counts,
             'operation_pair_occurrences':pairs,'singleton_service_count':sum(len(es)==1 for es in groups.values()),
             'service_contributions':contributions}
    if not signature:support.update(empty_token_membership_count=sum(empty_counts.values()),lexical_pairs_with_nonempty_union=lexical_pairs)
    convention='ALL_OPERATION_SERVICES_SINGLETONS' if not pairs else ('NO_LEXICAL_EVIDENCE' if not signature and not lexical_pairs else None)
    return result(fsum(contributions.values())/len(groups),support,convention)


def type_cover_size(membership):
    value=cover_ned((e,s) for e,services in membership.items() for s in set(services))
    return dict(value,is_convention=False,convention_code=None)


def reference_cover(membership,labels):
    require(set(labels)<=set(membership),'UNKNOWN_REFERENCE_MEMBERSHIP')
    if not labels:return {f:nonvalue('EMPTY_REFERENCE_POPULATION','UNDEFINED') for f in ('Omega','precision','recall','f1')}
    require(all(isinstance(membership[e],(set,frozenset,list,tuple)) for e in labels),'UNKNOWN_REFERENCE_MEMBERSHIP')
    members={e:set(membership[e]) for e in labels};hp=Counter();hr=Counter();agree=tp=fp=fn=tn=0
    for u,v in combinations(sorted(labels),2):
        p=len(members[u]&members[v]);r=int(labels[u]==labels[v]);hp[p]+=1;hr[r]+=1;agree+=p==r
        tp+=p>0 and r>0;fp+=p>0 and r==0;fn+=p==0 and r>0;tn+=p==0 and r==0
    total=choose(len(labels));expected=sum(n*hr[j] for j,n in hp.items());den=total*total-expected;num=total*agree-expected
    require(tp+fp+fn+tn==total and (den!=0 or agree==total),'INVALID_OMEGA_COUNTS')
    support={'n':len(labels),'C':total,'TP':tp,'FP':fp,'FN':fn,'TN':tn,'Ppos':tp+fp,'Rpos':tp+fn,
             'predicted_share_histogram':dict(sorted(hp.items())),'reference_share_histogram':dict(sorted(hr.items())),
             'equal_share_count':agree,'expected_agreement_numerator':expected,'omega_integer_numerator':num,'omega_integer_denominator':den,
             'assigned_reference_entities':sum(bool(ss) for ss in members.values()),'known_empty_reference_entities':sum(not ss for ss in members.values())}
    results={'Omega':result(num/den if den else 1.0,support,'EXACT_DEGENERATE_PAIR_AGREEMENT' if not den else None)}
    for f,n,d in [('precision',tp,tp+fp),('recall',tp,tp+fn),('f1',2*tp,2*tp+fp+fn)]:
        results[f]=result(n/d if d else 0.0,dict(support,numerator=n,denominator=d,zero_division=0),'ZERO_PAIR_DENOMINATOR' if not d else None)
    return results
