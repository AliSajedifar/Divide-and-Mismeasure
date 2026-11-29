"""Test the eight previously identified both-empty identifiers and an unaffected sibling."""
import inspect
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "graph_embedding"))
import nltk
import embeddings


def main():
    nltk.data.path[:] = [os.environ.get("NLTK_DATA", str(ROOT / "resources/nltk_data"))]
    rows = json.loads(Path(__file__).with_name("identifier-boundary.json").read_bytes())
    ids = [r["canonical_id"] for r in rows]
    # A method with lexical support shares the first node's otherwise empty owner.
    axis = rows + [dict(canonical_id="fixture", qualified_type=rows[0]["qualified_type"], semantic_member="reserveSeat")]
    original = embeddings.adapted_lexical_inputs(axis)
    result = embeddings.adapted_lexical_inputs(axis, lexical_fallback=True)
    assert inspect.signature(embeddings.create_adapted_embeddings).parameters["lexical_fallback"].default is False
    assert len(set(ids)) == 8 and result["fallback_count"] == len(ids)
    assert [p["canonical_id"] for p in result["node_provenance"]] == ids + ["fixture"]
    for node in result["node_provenance"][:-1]:
        assert node["fallback_activated"] and not node["original_filtered_method_tokens"] and not node["original_filtered_owner_tokens"]
        assert node["fallback_method_tokens"] == embeddings.custom_tokenize(node["method_source"], [])
        assert node["fallback_owner_tokens"] == [t for owner in node["owner_sources"] for t in embeddings.custom_tokenize(owner, [])]
        assert node["effective_method_tokens"] or node["effective_owner_tokens"]
    sibling = result["node_provenance"][-1]
    assert not sibling["fallback_activated"] and sibling["final_branch"] == "method_only"
    assert sibling["effective_method_tokens"] == original["effective_method_tokens"]["fixture"]
    assert sibling["effective_owner_tokens"] == original["effective_owner_tokens"]["fixture"] == []
    print("Eight both-empty identifiers and one method-only sibling verified")


if __name__ == "__main__":
    main()
