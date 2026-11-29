"""Mass-conserving measurement of saved threshold covers; no soft probabilities."""
from collections import Counter, defaultdict
from fractions import Fraction
from math import fsum, log, prod

from .contracts import require, outcome, stable
from .metrics.cohesion import tokens, jaccard, choose
from .publication_metrics import complete_signature, signature_serialization, CHM_ID

PROFILE = 'mono2micro_fractional_overlap_cover_v1'
CONDITION = 'mo2om_native_threshold_overlap'


def validate_graph(graph, population):
    require(graph and graph.get('available') is True, 'CALL_GRAPH_NOT_AVAILABLE', status='UNAVAILABLE')
    require(graph.get('valid') is True, 'INVALID_CALL_GRAPH')
    require(graph.get('complete') is True, 'DECLARED_CALL_SCOPE_INCOMPLETE', status='UNAVAILABLE')
    require(graph.get('count_mode')=='CALLSITE_TARGET_ENTITY', 'UNSUPPORTED_COUNT_MODE')
    require(isinstance(graph.get('positive_pairs'),list), 'INVALID_GRAPH_PAIRS')
    seen=set()
    for a,b,n in graph['positive_pairs']:
        require(a in population and b in population,'INVALID_CALLABLE_ENDPOINT')
        require(type(n) is int and n>0,'INVALID_CALL_COUNT')
        require((a,b) not in seen,'DUPLICATE_AGGREGATE_PAIR');seen.add((a,b))


def cover_support(memberships, population):
    require(set(memberships)<=set(population),'MEMBERSHIP_OUTSIDE_POPULATION')
    cover={o:frozenset(memberships.get(o,())) for o in sorted(population)}
    require(all(all(isinstance(s,str) and s for s in group) for group in cover.values()),'INVALID_COVER_SERVICE')
    assigned={o:ss for o,ss in cover.items() if ss};mass=defaultdict(Fraction)
    for ss in assigned.values():
        for s in ss:mass[s]+=Fraction(1,len(ss))
    total=sum(mass.values(),Fraction())
    require(total==len(assigned),'FRACTIONAL_MASS_NOT_CONSERVED')
    multiplicity=sum(map(len,assigned.values()))
    support=dict(base_count=len(population),assigned_unique_count=len(assigned),unassigned_count=len(population)-len(assigned),
        membership_count=multiplicity,overlap_count=sum(len(ss)>1 for ss in assigned.values()),
        duplication_factor=multiplicity/len(assigned) if assigned else 0.0,
        coverage=len(assigned)/len(population) if population else 0.0,
        total_fractional_mass=float(total),service_mass={s:float(v) for s,v in sorted(mass.items())},
        exact_service_mass={s:[v.numerator,v.denominator] for s,v in sorted(mass.items())},
        K=len(mass),unassigned_ids=sorted(set(population)-set(assigned)),
        cover_fingerprint=stable({o:sorted(ss) for o,ss in cover.items()}),mass_conservation_exact=True)
    return assigned,dict(mass),support


def fractional_structural(memberships, graph, population):
    validate_graph(graph,population)
    cover,masses,support=cover_support(memberships,population)
    k=len(masses);require(k>0,'NO_ASSIGNED_CALLABLES')
    blocks=Counter();weights=[];boundary=[];pred=defaultdict(set);included=0;excluded=0
    for a,b,n in sorted(graph['positive_pairs']):
        if a==b:continue
        if a not in cover or b not in cover:excluded+=1;continue
        aa,bb=cover[a],cover[b];den=len(aa)*len(bb)
        for s in aa:
            for t in bb:blocks[s,t,den]+=1
        weight=1+log(n);weights.append(weight);boundary.append(weight*(1-len(aa&bb)/den))
        pred[b].add(a);included+=1
    block_mass=defaultdict(Fraction)
    for (s,t,den),number in blocks.items():block_mass[s,t]+=Fraction(number,den)
    require(sum(block_mass.values(),Fraction())==included,'EDGE_BLOCK_MASS_NOT_CONSERVED')
    intra=fsum(float(block_mass[s,s]/(n*n)) for s,n in sorted(masses.items()))/k
    inter=fsum(float(v/(masses[s]*masses[t])) for (s,t),v in sorted(block_mass.items()) if s!=t)/(k*(k-1)) if k>1 else None
    sm=outcome(value=intra-inter) if k>1 else outcome('UNDEFINED','SINGLE_SERVICE_BASELINE_UNDEFINED')
    total=fsum(weights);cross=fsum(boundary)
    icp=outcome(value=cross/total if total else 0.0,support=dict(total_weight=total,boundary_weight=cross,positive_distinct_pair_count=included))
    icp['evidence_flags']=['ZERO_OBSERVED_CALL_WEIGHT_CONVENTION'] if total==0 else []
    exposures={s:[] for s in sorted(masses)}
    for v,predecessors in sorted(pred.items()):
        for s in sorted(cover[v]):
            inside=prod(1/len(cover[u]) if s in cover[u] else 0.0 for u in sorted(predecessors))
            exposures[s].append((1-inside)/len(cover[v]))
    exposure={s:fsum(v) for s,v in exposures.items()}
    ifn=outcome(value=fsum(exposure.values())/k,support=dict(provider_exposure=exposure,distinct_predecessor_counts={v:len(p) for v,p in sorted(pred.items())}))
    sm['support'].update(intra_mean=intra,ordered_inter_mean=inter)
    for row in (sm,icp,ifn):
        row['support'].update(support,included_distinct_pairs=included,excluded_unassigned_endpoint_pairs=excluded,
            edge_block_mass=float(sum(block_mass.values(),Fraction())),edge_block_mass_conserved=True,
            graph_present_valid_complete=True,interpretation='UNIFORM_NATIVE_THRESHOLD_MEMBERSHIP_FRACTIONS_NOT_CALIBRATED_SOFT_SCORES')
    return dict(SM=sm,Static_ICP=icp,IFN=ifn)


def fractional_ned(memberships,population):
    _,mass,support=cover_support(memberships,population)
    total=sum(mass.values(),Fraction());k=len(mass)
    require(total>0,'NO_ASSIGNED_NAMED_OPERATIONS')
    outside=sum((n for n in mass.values() if not total<=2*k*n<=3*total),Fraction())
    return outcome(value=float(outside/total),support=dict(support,out_of_band_mass=float(outside),
        band_comparison='EXACT_RATIONAL_INCLUSIVE',mass_scope='FRACTIONAL_NAMED_OPERATION_MEMBERSHIP'))


def fractional_cohesion(operations,memberships,signature=False):
    cover,masses,support=cover_support(memberships,set(operations))
    require(masses,'NO_ASSIGNED_NAMED_OPERATIONS')
    groups={s:Counter() for s in sorted(masses)};sizes=Counter();squares=defaultdict(Fraction)
    counts=Counter();evidence={};unknown=0;empty=Counter()
    for oid,ss in sorted(cover.items()):
        op=operations[oid];require(op.get('inventory_known') is True and not op.get('inventory_error'),'INVALID_OPERATION_INVENTORY')
        if signature:
            a,b,c=complete_signature(op);key=(frozenset(a),frozenset(b));counts.update(c)
            unknown+=int(c['completed_signature_operation_count']>0);evidence[oid]=signature_serialization(a,b)
        else:
            require(not op.get('name_error'),'INVALID_OPERATION_NAME');key=tokens(op['name'])
        den=len(ss)
        for s in sorted(ss):
            groups[s][key,den]+=1;sizes[s]+=1;squares[s]+=Fraction(1,den*den)
            if not signature and not key:empty[s]+=1
    scores={};pair_mass={};pairs={};empty_pair_count=0
    for s,group in groups.items():
        pm=(masses[s]**2-squares[s])/2
        require(pm>=0,'NEGATIVE_PAIR_MASS');pair_mass[s]=float(pm);pairs[s]=choose(sizes[s])
        empty_pair_count+=choose(empty[s])
        if pm==0:scores[s]=1.0;continue
        items=list(group.items())
        def terms():
            for ((_,den),number) in items:yield choose(number)/(den*den)
            for i,((a,da),na) in enumerate(items):
                for (b,db),nb in items[i+1:]:
                    sim=(jaccard(a[0],b[0])+jaccard(a[1],b[1]))/2 if signature else jaccard(a,b)
                    yield na*nb*sim/(da*db)
        scores[s]=fsum(terms())/float(pm)
    flags=[]
    if any(m==0 for m in pair_mass.values()):flags.append('DEGENERATE_SERVICE_CONTRIBUTIONS')
    if not sum(pairs.values()):flags.append('NO_COMPARABLE_OPERATION_PAIRS')
    if not signature and empty_pair_count:flags.append('EMPTY_LEXICAL_PAIR_CONTRIBUTIONS')
    if not signature and sum(pairs.values()) and empty_pair_count==sum(pairs.values()):flags.append('NO_LEXICAL_EVIDENCE')
    if signature and unknown:flags.append('CONSERVATIVE_NONMATCHING_UNKNOWN_SIGNATURE_EVIDENCE')
    support.update(operation_count=len(cover),operation_membership_count=sum(sizes.values()),
        service_operation_sizes=dict(sizes),service_pair_counts=pairs,service_pair_mass=pair_mass,
        operation_pair_count=sum(pairs.values()),services_with_zero_operations=0,
        services_with_one_operation=sum(n==1 for n in sizes.values()),service_contributions=scores)
    if signature:support.update(counts,unknown_operation_count=unknown,unknown_signature_fraction=unknown/len(cover),
        explicit_signature_fraction=counts['explicit_signature_operation_count']/len(cover),
        signature_evidence_fingerprint=stable(evidence),signature_representation_id=CHM_ID,
        interpretation='CONSERVATIVE_EVIDENCE_COMPLETION_NOT_RECOVERED_SEMANTIC_TYPES')
    return dict(outcome(value=fsum(scores.values())/len(scores),support=support),evidence_flags=flags)


def measure(operations,callable_memberships,named_memberships,graph,population):
    result=fractional_structural(callable_memberships,graph,population)
    result['NED_R']=fractional_ned(named_memberships,set(operations))
    result['CHD']=fractional_cohesion(operations,named_memberships)
    result['CHM_E']=fractional_cohesion(operations,named_memberships,True)
    return result
