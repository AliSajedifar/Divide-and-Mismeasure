"""Exercise the ordinary hosted archive contract on synthetic transport data."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hosted/runtime"))
from contracts import archive_check, zip_files


class Transport(unittest.TestCase):
    def test_member_bytes_and_scope(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            member = root / "original"
            member.write_bytes(b"synthetic transport fixture")
            good = root / "upload.zip"
            zip_files(good, {"axis.json": member}, {"job": "synthetic"})
            manifest = archive_check(good)
            self.assertEqual([r["path"] for r in manifest["files"]], ["axis.json"])
            with ZipFile(root / "changed.zip", "x") as archive:
                archive.writestr("axis.json", b"changed")
                archive.writestr("MANIFEST.json", json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                archive_check(root / "changed.zip")
            with ZipFile(root / "extra.zip", "x") as archive:
                archive.writestr("axis.json", member.read_bytes())
                archive.writestr("unbound", b"")
                archive.writestr("MANIFEST.json", json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, "Unmanifested"):
                archive_check(root / "extra.zip")

    def test_committed_row_recovery(self):
        from contracts import sha, write
        from hosted_science import Backend

        with TemporaryDirectory() as name:
            root = Path(name)
            rows = root / "encode/rows"
            rows.mkdir(parents=True)
            row = rows / "00.npy"
            original = b"opaque row fixture"
            row.write_bytes(original)
            recipe = {"fixed": "fixture"}
            write(rows / "00.json", dict(identity=recipe, native_key="x", ordinal=0, sha256=sha(row)))
            backend = Backend(root, root, {})
            backend.snapshot_rows(root)
            row.write_bytes(b"damaged")
            backend.restore_rows(root, recipe)
            self.assertEqual(row.read_bytes(), original)
            with self.assertRaisesRegex(ValueError, "different frozen encoding identity"):
                backend.restore_rows(root, {"different": "identity"})

    def test_existing_writer(self):
        from contracts import read, write
        from hosted_control import writer

        with TemporaryDirectory() as name:
            state = Path(name)
            claim = state / "active-writer.json"
            write(claim, {"session": "prior"})
            with self.assertRaises(FileExistsError):
                with writer(state):
                    self.fail("Existing writer claim was displaced")
            self.assertEqual(read(claim), {"session": "prior"})


if __name__ == "__main__":
    unittest.main()
