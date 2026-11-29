"""Explicit immutable release dispatch; 0.4.6 remains the default contract."""

def members(version="046"):
    if version == "046":
        from .bindings import MEMBERS
    elif version == "048":
        from .bindings048 import MEMBERS
    elif version == "0410":
        from .bindings0410 import MEMBERS
    else:
        raise ValueError("unsupported Python release: " + str(version))
    return MEMBERS


def binding_version(binding):
    formats = {"python046-exact-raw-v1": "046", "python048-exact-raw-v1": "048", "python0410-exact-raw-v1": "0410"}
    if binding["format"] not in formats:
        raise ValueError("unsupported Python raw context format")
    return formats[binding["format"]]


def witness_ids(raw):
    if raw.version == "048":
        from .bindings048 import RALPH_PARTIAL_IDS, LMS_ROUTE_IDS
    elif raw.version == "046":
        from .bindings import RALPH_PARTIAL_IDS, LMS_ROUTE_IDS
    else:
        raise ValueError("0410 receiving is supported; historical package witness publication is not")
    return (*RALPH_PARTIAL_IDS, *LMS_ROUTE_IDS)
