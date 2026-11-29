"""Check an ordinary profile 1.3 packet with the installed Evaluation reader."""
import argparse
import sys

from mono2micro_eval.contracts import InputError, PROFILE, require
from mono2micro_eval.packet import load_packet


def verify(packet):
    manifest, rows, digests = load_packet(packet)
    require(manifest.get("profile_id") == PROFILE and not manifest.get("study_policy"),
            "EXPECTED_ORDINARY_PROFILE", PROFILE)
    return len(rows), manifest["status_counts"], digests


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet", help="Directory containing manifest.json and results.jsonl")
    try:
        count, statuses, hashes = verify(parser.parse_args().packet)
    except InputError as exc:
        print(exc, file=sys.stderr)
        return 2
    print(f"{count} rows, {statuses}")
    for name, digest in hashes.items():
        print(f"{digest}  {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
