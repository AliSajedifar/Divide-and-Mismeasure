"""Versioned common evidence, independent of methods and R10 history."""
from collections import Counter, defaultdict
from .contracts import InputError, require, unique_index, stable, fields, COUNT_MODES
import math

def boolean_state(value, reason, detail=""):
    """Only a Boolean true establishes evidence; null/missing remain unknown."""
    require(value is None or type(value) is bool, reason, detail)
    return value is True

def span(value):
    require(isinstance(value, dict), "SIGNATURE_SPAN_NOT_AVAILABLE")
    a, b = value.get("start_utf8_byte"), value.get("end_utf8_byte")
    require(type(a) is int and type(b) is int and 0 <= a <= b and isinstance(value.get("file_id"), str), "INVALID_SIGNATURE_SPAN")
    return value["file_id"], a, b

def contains(outer, inner):
    return outer[0] == inner[0] and outer[1] <= inner[1] <= inner[2] <= outer[2]

def signature(op, parameters, detail, complete):
    """Return atoms or a local CHM issue. No source parsing or name heuristic."""
    try:
        require(complete, "SIGNATURE_INVENTORY_INCOMPLETE")
        require(detail is not None, "EXECUTABLE_DETAIL_NOT_AVAILABLE")
        declaration = span(op.get("declaration_span"))
        body = span(op["body_span"]) if op.get("body_span") else None
        require(body is None or contains(declaration, body), "BODY_OUTSIDE_DECLARATION")
        retained = []; excluded = 0
        for parameter in parameters:
            ps = span(parameter.get("declaration_span"))
            require(contains(declaration, ps), "PARAMETER_OUTSIDE_DECLARATION")
            if body and contains(body, ps): excluded += 1; continue
            require(body is None or ps[2] <= body[1], "PARAMETER_OVERLAPS_BODY")
            retained.append((ps[1], parameter))
        retained.sort(key=lambda x: x[0])
        types = [p.get("declared_type_syntax") for _, p in retained]
        require(isinstance(op.get("source_parameter_types"), list) and types == op["source_parameter_types"], "FORMAL_PARAMETER_RECONCILIATION_FAILED")
        atoms = set()
        for _, p in retained:
            name, typ = p.get("name"), p.get("declared_type_syntax")
            require(isinstance(name, str) and bool(name.strip()), "PARAMETER_NAME_NOT_AVAILABLE")
            require(isinstance(typ, str) and bool(typ.strip()) and typ not in ("<unresolved>", "<unknown>"), "PARAMETER_TYPE_NOT_AVAILABLE")
            atoms.update((name, typ))
        if op["executable_kind"] == "CONSTRUCTOR": returns = set()
        else:
            ret = detail.get("return_type_syntax")
            require(isinstance(ret, str) and bool(ret.strip()) and ret not in ("<unresolved>", "<unknown>"), "RETURN_TYPE_NOT_AVAILABLE")
            returns = set() if ret == "void" else {ret}
        return {"signature_known": True, "input_atoms": sorted(atoms), "output_atoms": sorted(returns), "excluded_body_parameters": excluded}
    except InputError as exc:
        return {"signature_known": False, "input_atoms": None, "output_atoms": None, "signature_issue": exc.reason}

def normalize_calls(data, entities, executables, excluded=None):
    excluded = excluded or set()
    fields(data, {'invocation_sites': list, 'relations': list}, 'INVALID_CALL_EVIDENCE')
    sites = unique_index(data["invocation_sites"], "id")
    seen_site = {}; objects = {"TYPE": set(), "EXECUTABLE": set()}; counts = {u: Counter() for u in objects}
    resolution = Counter(); duplicate_records = 0
    for rel in data["relations"]:
        fields(rel, {'kind': str}, 'INVALID_CALL_RECORD')
        if rel["kind"] != "INVOKES_DECLARED": continue
        fields(rel, {'source_id': str, 'site_id': str, 'target_reference': dict, 'declared_target': dict}, 'INVALID_CALL_RECORD')
        caller, sid, target = rel["source_id"], rel["site_id"], rel["target_reference"]
        if caller in excluded or (target.get('reference_kind') == 'LOCAL' and target.get('stable_id') in excluded):
            resolution['KNOWN_OUT_OF_SCOPE'] += 1
            continue
        require(sid in sites and caller in executables, "INVALID_CALL_SITE_OR_CALLER", sid)
        site = sites[sid]
        fields(site, {'caller_id': str, 'kind': str, 'declared_target': dict}, 'INVALID_CALL_SITE')
        fields(rel['declared_target'], {'status': str}, 'INVALID_CALL_RECORD')
        fields(site['declared_target'], {'status': str}, 'INVALID_CALL_SITE')
        fields(target, {'reference_kind': str}, 'INVALID_CALL_TARGET')
        require(site["caller_id"] == caller and site["kind"] in ("METHOD_CALL", "CONSTRUCTOR_CALL"), "CALL_SITE_CALLER_CONTRADICTION", sid)
        require(rel["declared_target"]["status"] == site["declared_target"]["status"], "CALL_SITE_TARGET_CONTRADICTION", sid)
        if target["reference_kind"] == "UNRESOLVED":
            require(site["declared_target"]["status"] not in ("RESOLVED_LOCAL", "RESOLVED_EXTERNAL") and target.get("descriptor") == site["declared_target"].get("descriptor"), "CALL_SITE_TARGET_CONTRADICTION", sid)
        else:
            require(target == site["declared_target"].get("target"), "CALL_SITE_TARGET_CONTRADICTION", sid)
        require(rel.get("evidence_channel") == "JAVA_DECLARED_TARGET", "UNSUPPORTED_CALL_CHANNEL")
        identity = (caller, stable(target), rel["declared_target"]["status"])
        if sid in seen_site:
            require(seen_site[sid] == identity, "CONTRADICTORY_SITE_RECORD", sid)
            duplicate_records += 1
            continue
        seen_site[sid] = identity
        kind = target["reference_kind"]; resolution[kind] += 1
        if kind != "LOCAL":
            require(kind in ("EXTERNAL", "UNRESOLVED"), "UNKNOWN_TARGET_REFERENCE_KIND", kind)
            continue
        fields(target, {'stable_id': str}, 'INVALID_CALL_TARGET'); callee = target["stable_id"]
        require(callee in executables, "LOCAL_TARGET_NOT_IN_REGISTRY", callee)
        for unit, src, dst in (("EXECUTABLE", caller, callee), ("TYPE", executables[caller]["owner_type_id"], executables[callee]["owner_type_id"])):
            require(src in entities[unit] and dst in entities[unit], "LOCAL_ENDPOINT_OUTSIDE_DECLARED_REGISTRY", f"{src} -> {dst}")
            key = (sid, dst)
            if key not in objects[unit]: counts[unit][src, dst] += 1; objects[unit].add(key)
    return {unit: [(a, b, n) for (a, b), n in sorted(cs.items())] for unit, cs in counts.items()}, dict(resolution), duplicate_records

def java_bundle(project, store, retain_source=False):
    data, observed = store.json(project["evidence"], with_observation=True)
    fields(data, {'analysis': dict, 'repository_snapshots': list, 'entities': list, 'executables': list, 'coverage': dict}, 'INVALID_JAVA_BUNDLE')
    require(data.get("analysis", {}).get("schema_version") == "2.1", "UNSUPPORTED_EVIDENCE_SCHEMA", status="UNAVAILABLE")
    snapshots = data["repository_snapshots"]
    require(len(snapshots) == 1 and snapshots[0]["id"] == project["source_snapshot_id"], "SOURCE_SNAPSHOT_MISMATCH")
    registry = unique_index(data["entities"], "id")
    executables = unique_index(data["executables"], "entity_id")
    for item in registry.values(): fields(item, {'kind': str, 'inclusion_state': str}, 'INVALID_ENTITY_RECORD')
    require(set(executables) <= set(registry), 'EXECUTABLE_NOT_IN_REGISTRY')
    for item in executables.values(): fields(item, {'owner_type_id': str, 'executable_kind': str, 'implicit': bool, 'origin': str}, 'INVALID_EXECUTABLE_RECORD')
    types = {k for k, x in registry.items() if x["kind"] == "TYPE" and x["inclusion_state"] == "INCLUDED"}
    exids = {k for k in executables if registry[k]["inclusion_state"] == "INCLUDED"}
    for k in exids: require(executables[k]["owner_type_id"] in types, "EXECUTABLE_OWNER_NOT_IN_REGISTRY", k)
    units = {"TYPE": types, "EXECUTABLE": exids}
    coverage = data["coverage"]
    completion = store.json(project["completion"]) if project.get("completion") else None
    complete = coverage.get("conserved") is True and coverage.get("conservation_checks", {}).get("entity.declaration") is True
    if project.get('completion') is not None:
        fields(completion, {'canonicalSha256': str, 'outcome': str}, 'INVALID_COMPLETION_EVIDENCE')
        require(completion['canonicalSha256'] == observed['observed_sha256'], "COMPLETION_DIGEST_MISMATCH")
        require(completion.get("outcome") == "SUCCESS", "SOURCE_EXTRACTION_INCOMPLETE", status="UNAVAILABLE")
    else:
        require(project.get("inventory_complete") is True, "COMPLETION_EVIDENCE_NOT_AVAILABLE", status="UNAVAILABLE")
    params = defaultdict(list); details = {}; families = []; signature_issue = None; name_issues = {}
    extensions = data.get('extensions', [])
    if not isinstance(extensions, list):
        signature_issue = InputError('INVALID_SIGNATURE_EXTENSIONS').record(); extensions = []
    for extension in extensions:
        try:
            fields(extension, {'namespace': str}, 'INVALID_SIGNATURE_EXTENSION')
            if extension['namespace'] != 'org.mono2micro.java.staticsemantics': continue
            fields(extension, {'payload': dict}, 'INVALID_SIGNATURE_EXTENSION')
            payload = extension['payload']; fields(payload, {'declarations': list, 'coverage_families': list}, 'INVALID_SIGNATURE_EXTENSION')
            families.extend(payload['coverage_families'])
            for decl in payload['declarations']:
                fields(decl, {'kind': str}, 'INVALID_SIGNATURE_DECLARATION')
                if decl['kind'] == 'PARAMETER':
                    fields(decl, {'owner_id': str}, 'INVALID_SIGNATURE_DECLARATION'); params[decl['owner_id']].append(decl)
                elif decl['kind'] == 'EXECUTABLE_DETAIL' and decl.get('base_entity_id'):
                    require(isinstance(decl['base_entity_id'], str), 'INVALID_SIGNATURE_DECLARATION')
                    if decl['base_entity_id'] in details:
                        name_issues[decl['base_entity_id']] = InputError('DUPLICATE_EXECUTABLE_DETAIL').record()
                    require(decl['base_entity_id'] not in details, 'DUPLICATE_EXECUTABLE_DETAIL')
                    details[decl['base_entity_id']] = decl
        except InputError as exc: signature_issue = exc.record()
    sig_complete = False
    try:
        for family in families: fields(family, {'family': str}, 'INVALID_SIGNATURE_COVERAGE')
        signature_families = [f for f in families if f['family'] in ('declaration.PARAMETER', 'declaration.EXECUTABLE_DETAIL')]
        for family in signature_families: fields(family, {'observed_native': int, 'terminal_count': int, 'emitted': int}, 'INVALID_SIGNATURE_COVERAGE')
        sig_complete = bool(signature_families) and all(f['observed_native'] == f['terminal_count'] == f['emitted'] and not any(f.get(k, 0) for k in ('silent_loss', 'unobservable', 'dropped_explicit', 'unsupported_terminal')) for f in signature_families)
    except InputError as exc: signature_issue = exc.record()
    operations = {}
    for oid in sorted(exids):
        op = executables[oid]
        if op["executable_kind"] not in ("METHOD", "CONSTRUCTOR") or op["implicit"] or op["origin"] != "HANDWRITTEN": continue
        name = registry[oid].get('name'); name_source = 'entities.name'
        name_issue = None
        if op['executable_kind'] == 'CONSTRUCTOR':
            detail = details.get(oid, {})
            name = detail.get('name'); name_source = 'org.mono2micro.java.staticsemantics.EXECUTABLE_DETAIL.name'
            name_issue = name_issues.get(oid)
            if not name_issue and (not isinstance(name, str) or not name.strip() or name == '<init>'):
                name_issue = InputError('CONSTRUCTOR_SOURCE_NAME_NOT_AVAILABLE', oid, 'UNAVAILABLE').record()
            if not name_issue and 'exact_name_slice' in detail and detail['exact_name_slice'] != name:
                name_issue = InputError('CONTRADICTORY_CONSTRUCTOR_SOURCE_NAME', oid).record()
            if name_issue: name = None
        operations[oid] = {"id": oid, "owner_id": op["owner_type_id"], "name": name, "name_source": name_source, "inventory_known": complete, "origin": op["origin"], **signature(op, params[oid], details.get(oid), sig_complete)}
        if name_issue: operations[oid]['name_error'] = name_issue
        if signature_issue: operations[oid].update(signature_known=False, signature_error=signature_issue)
    graph_issue = None; graphs = {}; resolution = {}; duplicates = 0
    try:
        require(coverage.get("conservation_checks", {}).get("relation.invocation") is True, "CALL_INVENTORY_INCOMPLETE", status="UNAVAILABLE")
        excluded = {k for k, item in registry.items() if item['inclusion_state'] == 'EXCLUDED'}
        graphs, resolution, duplicates = normalize_calls(data, units, executables, excluded)
    except InputError as exc: graph_issue = exc.record()
    owners = {eid: executables[eid]['owner_type_id'] for eid in exids}
    owner_issue = None
    for eid, owner in owners.items():
        if registry[eid].get('owner_id') != owner:
            owner_issue = InputError('CONTRADICTORY_OWNER_LINK', eid).record()
            break
    summary = {"schema": "java-canonical-2.1", "achieved_mode": data["analysis"]["achieved_mode"], "snapshot": snapshots[0], "inventory_complete": complete,
               "entity_counts": {u: len(ids) for u, ids in units.items()}, "eligible_operations": len(operations), "call_resolution_counts": resolution,
               "call_inventory_conserved": coverage.get("conservation_checks", {}).get("relation.invocation"), "duplicate_call_records": duplicates,
               "operation_inventory_known": complete, "signature_known_operations": sum(o["signature_known"] for o in operations.values()),
               "excluded_body_parameters": sum(o.get("excluded_body_parameters", 0) for o in operations.values()),
               "graph_issue": graph_issue, "graph_policy": "Observed directed JAVA_DECLARED_TARGET; external and unresolved targets excluded, not zero missing mass."}
    return {**({"_source_bundle": data} if retain_source else {}), 'executable_owners': owners, 'owner_issue': owner_issue, "units": units, "operations": operations, "graphs": graphs, "graph_issues": {u: graph_issue for u in units} if graph_issue else {}, "count_modes": {u: 'CALLSITE_TARGET_ENTITY' for u in units}, "unit_policies": {'TYPE': {'policy_id': 'java_canonical_2.1_class_v1', 'semantics': 'JAVA_CLASS'}}, "summary": summary, "source_snapshot_id": snapshots[0]["id"], "inventory_complete": complete}

def normalized(project, store):
    data = store.json(project["evidence"])
    fields(data, {'source_snapshot_id': str, 'populations': dict}, 'INVALID_NORMALIZED_EVIDENCE')
    require(data.get("schema_version") == "mono2micro_project_evidence_v1", "UNSUPPORTED_EVIDENCE_SCHEMA", status="UNAVAILABLE")
    require(data["source_snapshot_id"] == project["source_snapshot_id"], "SOURCE_SNAPSHOT_MISMATCH")
    units = {}
    for unit, ids in data["populations"].items():
        require(isinstance(ids, list) and all(isinstance(x, str) for x in ids) and len(ids) == len(set(ids)), "DUPLICATE_OR_INVALID_ENTITY_ID")
        units[unit] = set(ids)
    operation_issue = None
    try:
        operations = unique_index(data.get("operations", []), "id")
    except InputError as exc:
        operations = {}; operation_issue = exc.record()
    for op in operations.values():
        if not isinstance(op.get('owner_id'), str) or not any(op['owner_id'] in units.get(u, set()) for u in ('TYPE', 'FILE', 'MODULE', 'PHYSICAL_SOURCE')):
            operation_issue = InputError('INVALID_OPERATION_OWNER', op['id']).record()
        for field, error_key, reason in (('inventory_known', 'inventory_error', 'INVALID_OPERATION_INVENTORY_STATE'), ('signature_known', 'signature_error', 'INVALID_SIGNATURE_STATE')):
            try: boolean_state(op.get(field), reason, op['id'])
            except InputError as exc: op[error_key] = exc.record()
        if op.get("signature_known") is True:
            if not all(isinstance(op.get(k), list) and all(isinstance(a, str) and a.strip() for a in op[k]) for k in ("input_atoms", "output_atoms")):
                op['signature_error'] = InputError('INVALID_SIGNATURE_ATOMS', op['id']).record()
                op['signature_known'] = False
    graphs = {}; graph_issues = {}; modes = {}
    graph_data = data.get('graphs', {})
    if not isinstance(graph_data, dict):
        graph_issues = {u: InputError('INVALID_GRAPH_CONTAINER').record() for u in units}; graph_data = {}
    for unit, graph in graph_data.items():
        try:
            require(isinstance(graph, dict), 'INVALID_GRAPH_RECORD')
            if not boolean_state(graph.get('available'), 'INVALID_GRAPH_AVAILABILITY_STATE', unit): continue
            modes[unit] = graph.get('count_mode')
            require(modes[unit] in COUNT_MODES, "UNSUPPORTED_COUNT_MODE", status="UNAVAILABLE")
            require(unit in units and isinstance(graph.get('positive_pairs'), list), 'INVALID_GRAPH_POPULATION')
            seen = set(); edges = []
            for row in graph["positive_pairs"]:
                require(isinstance(row, list) and len(row) == 3, 'INVALID_NORMALIZED_EDGE')
                u, v, n = row
                require(isinstance(u, str) and isinstance(v, str) and u in units[unit] and v in units[unit] and type(n) in (int, float) and math.isfinite(n) and n >= 0 and int(n) == n, "INVALID_NORMALIZED_EDGE")
                require((u, v) not in seen, "DUPLICATE_AGGREGATE_PAIR"); seen.add((u, v))
                if n > 0: edges.append((u, v, 1 if modes[unit] == 'BINARY_ENTITY_PAIR' else int(n)))
            graphs[unit] = sorted(edges)
        except InputError as exc: graph_issues[unit] = exc.record()
    complete = data.get("inventory_complete") is True
    policies = data.get('unit_policies', {}); policy_issues = {}
    if not isinstance(policies, dict):
        policies = {}; policy_issues = {u: InputError('INVALID_UNIT_POLICY').record() for u in units}
    for unit, policy in policies.items():
        if not isinstance(policy, dict) or not isinstance(policy.get('policy_id'), str) or not isinstance(policy.get('semantics'), str):
            policy_issues[unit] = InputError('INVALID_UNIT_POLICY', unit).record()
    owners = data.get('executable_owners', {}); owner_issue = None
    try:
        require(isinstance(owners, dict), 'INVALID_EXECUTABLE_OWNER_MAP')
        for eid, owner in owners.items():
            require(isinstance(eid, str) and isinstance(owner, str), 'INVALID_EXECUTABLE_OWNER_MAP')
            require(eid in units.get('EXECUTABLE', set()) and owner in units.get(data.get('executable_owner_unit','TYPE'), set()), 'OWNER_AXIS_ID_OUTSIDE_POPULATION', eid)
            if eid in operations: require(operations[eid].get('owner_id') == owner, 'CONTRADICTORY_OWNER_LINK', eid)
    except InputError as exc: owner_issue = exc.record()
    return {'executable_owners': owners if isinstance(owners, dict) else {}, 'owner_issue': owner_issue, "units": units, "operations": operations, "graphs": graphs, "graph_issues": graph_issues, "count_modes": modes, "operation_issue": operation_issue, "unit_policies": policies, 'unit_policy_issues': policy_issues, "source_snapshot_id": data["source_snapshot_id"], "inventory_complete": complete,
            "summary": {"schema": data["schema_version"], "achieved_mode": data.get("achieved_mode", "DECLARED_NORMALIZED_EVIDENCE"), "entity_counts": {u: len(ids) for u, ids in units.items()}, "eligible_operations": len(operations), "inventory_complete": complete, "call_resolution_counts": data.get("call_resolution_counts", {}), "graph_issues": graph_issues, 'operation_issue': operation_issue, "graph_policy": "Supplied normalized static calls with declared counted-object semantics."}}

def load(project, store, retain_source=False):
    route = project.get("evidence_format")
    if route == "java-canonical-2.1": ev = java_bundle(project, store, retain_source)
    elif route == "mono2micro_project_evidence_v1": ev = normalized(project, store)
    else: raise InputError("UNSUPPORTED_EVIDENCE_SCHEMA", str(route), "UNAVAILABLE")
    # Normalized observations, not paths or candidate labels, define evidence identity.
    fps = {'graphs': {u: stable({'pairs': ev['graphs'].get(u), 'mode': ev['count_modes'].get(u), 'issue': ev['graph_issues'].get(u)}) for u in ev['units']}}
    for family, keys in (('CHD', ('id', 'owner_id', 'name', 'inventory_known')), ('CHM', ('id', 'owner_id', 'signature_known', 'input_atoms', 'output_atoms', 'signature_issue', 'signature_error', 'inventory_known'))):
        records = [{**{k: op.get(k) for k in keys}, **({'inventory_error': op['inventory_error']} if 'inventory_error' in op else {}), **({'name_error': op['name_error']} if family == 'CHD' and 'name_error' in op else {})} for _, op in sorted(ev['operations'].items())]
        fps[family] = stable({'operations': records, 'inventory_complete': ev['inventory_complete'], 'issue': ev.get('operation_issue')})
    ev['fingerprints'] = fps
    ev['summary'].update(evidence_fingerprints=fps, count_modes=ev['count_modes'], unit_policies=ev['unit_policies'])
    return ev
