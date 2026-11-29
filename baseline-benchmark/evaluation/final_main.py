"""Compact support fields for repeated metric rows."""
OMIT_SUPPORT={'row_support','provider_ids','blocks','exact_blocks','service_contributions','service_pair_counts','signature_evidence_fingerprint'}

def compact_support(support):
    return {k:v for k,v in support.items() if k not in OMIT_SUPPORT}

