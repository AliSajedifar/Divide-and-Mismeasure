"""Explicit supported native versions, without a plugin framework."""
from importlib import import_module
from ..contracts import require, METHODS

READERS = {method: method.replace('-', '_') for method in METHODS}

def read(run, store):
    method = run["method_id"]
    require(method in METHODS, "UNSUPPORTED_METHOD", method, "UNAVAILABLE")
    require(run["native_format_id"] in (method+"-r10-v1", method+"-v1"), "UNSUPPORTED_NATIVE_FORMAT", run["native_format_id"], "UNAVAILABLE")
    candidates = import_module("."+READERS[method], __name__).read(run, store)
    # Current saved non-Java serializers retain class-shaped containers. The
    # run-bound axis declares their actual unit; this does not project members.
    if 'native_unit' in run:
        unit = run['native_unit']
        require(unit in ('TYPE', 'FILE', 'MODULE', 'PHYSICAL_SOURCE', 'EXECUTABLE'), 'INVALID_NATIVE_UNIT')
        require(method != 'magnet' or unit == 'EXECUTABLE', 'NATIVE_UNIT_CONTRADICTION')
        if unit != 'TYPE' and method != 'magnet':
            require(run.get('native_unit_evidence') is not None, 'NATIVE_UNIT_EVIDENCE_NOT_AVAILABLE', status='UNAVAILABLE')
            declaration = store.json(run['native_unit_evidence'])
            require(isinstance(declaration, dict) and declaration.get('unit_kind') == unit, 'NATIVE_UNIT_CONTRADICTION')
        for candidate in candidates:
            candidate.unit = unit
    return candidates
