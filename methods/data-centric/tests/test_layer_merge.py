"""Compilation and file-boundary checks for the native DCP layer merge."""
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from external_implementation import verified_files


class LayerMerge(unittest.TestCase):
    def test_absent_layer_and_unreadable_layer(self):
        configured = os.environ.get("DCP_IMPLEMENTATION_ROOT")
        if not configured:
            self.skipTest("Set DCP_IMPLEMENTATION_ROOT for the qualified native Java layer-merge test")
        source = verified_files(Path(configured))["sourceCodeParser/src/main/java/SaveExtractedClasses.java"]
        with tempfile.TemporaryDirectory(prefix="DCP layers ") as tmp:
            root = Path(tmp)
            harness = root / "MergeCheck.java"
            harness.write_text("class MergeCheck { public static void main(String[] args) throws Exception { "
                               "new SaveExtractedClasses().write(); } }", encoding="utf-8")
            subprocess.run(["javac", "-d", root, source, harness], check=True)
            command = ["java", "-cp", root, "MergeCheck"]
            (root / "Service.txt").write_text("service\n")
            (root / "Entity.txt").write_text("entity\n")
            merged = root / "AllClasses.txt"
            ok = subprocess.run(command, cwd=root, check=True, capture_output=True)
            self.assertEqual(ok.stderr, b"")
            self.assertEqual(merged.read_text().splitlines(), ["entity", "service"])
            before = merged.read_bytes()
            (root / "Mapper.txt").mkdir()
            error = subprocess.run(command, cwd=root, capture_output=True)
            self.assertNotEqual(error.returncode, 0)
            self.assertIn(b"Mapper.txt", error.stderr)
            self.assertEqual(merged.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
