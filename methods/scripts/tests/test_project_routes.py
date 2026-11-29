"""Focused ordinary-route checks against sealed publications and a historical CSV."""
import os
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

M = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(M/"scripts"))
from adapter_package import Package, destination


HIERDEC = os.environ.get("HIERDEC_PYTHON", sys.executable)
MO2OM = os.environ.get("MO2OM_PYTHON", sys.executable)


def publication(method):
    key = method.upper() + "_FOOD_PACKAGE"
    if key in os.environ:
        return Path(os.environ[key]).resolve(strict=True)
    if "METHODS_TEST_PUBLICATIONS" in os.environ:
        return Path(os.environ["METHODS_TEST_PUBLICATIONS"]) / method / "foodfrenzy/package"
    raise ValueError(f"Set {key} to the emitted FoodFrenzy package. See docs/DEVELOPING_METHODS.md")


class OrdinaryRoutes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base = os.environ.get("METHODS_TEST_SCRATCH")
        cls.temp = TemporaryDirectory(prefix="project route checks ", dir=base)
        cls.work = Path(cls.temp.name)
        cls.package = publication("hierdec")

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_readback_from_spaced_path_and_collision(self):
        pkg = self.work/"input with spaces"
        shutil.copytree(self.package, pkg)
        out = self.work/"complete result"
        cmd = [HIERDEC,"-B",M/"hierdec/scripts/run_static.py",
               "run","--package",pkg,"--out",out]
        result = subprocess.run(cmd, cwd=M.parent, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        csv = Path("logs/foodfrenzy/hierDec_foodfrenzy/layers.csv")
        saved = (out/csv).read_bytes()
        control = M/"hierdec/tests/fixtures/foodfrenzy-layers.csv"
        self.assertEqual(len(saved),1858)
        self.assertEqual(saved,control.read_bytes())
        result = subprocess.run(cmd, cwd=M.parent, capture_output=True)
        self.assertNotEqual(result.returncode,0)
        self.assertIn(b"FileExistsError",result.stderr)
        self.assertEqual((out/csv).read_bytes(),saved)

    def test_missing_and_changed_inputs(self):
        pkg = self.work/"incomplete package"
        shutil.copytree(self.package, pkg)
        feature = pkg/"semantic/class_tfidf.npy"
        feature.write_bytes(b"damaged fixture")
        with self.assertRaisesRegex(ValueError,"changed Adapter member"):
            Package(pkg,"hierdec")
        feature.unlink()
        with self.assertRaisesRegex(FileNotFoundError,"class_tfidf.npy"):
            Package(pkg,"hierdec")
        with self.assertRaisesRegex(ValueError,"msextractor"):
            Package(self.package,"msextractor")

    def test_output_isolation(self):
        with self.assertRaisesRegex(ValueError,"directory below"):
            destination(M/"examples/forbidden",True,self.package)
        with self.assertRaisesRegex(ValueError,"separate"):
            destination(self.work/"new-input/attempt",True,self.work/"new-input")
        with self.assertRaisesRegex(ValueError,"separate"):
            destination(self.work/"assets/attempt", True, self.package, self.work/"assets")
        self.assertFalse((self.work/"assets").exists())

    def test_java_worker_failure(self):
        # The JVM rejects this test-only option before the parser reads any Java source.
        cmd = [MO2OM,"-B",M/"mo2om/scripts/run_java.py","run",
               "--package",publication("mo2om"),"--out",self.work/"failed worker"]
        cmd.extend(["--implementation-root", os.environ["MO2OM_IMPLEMENTATION_ROOT"]])
        if os.environ.get("MO2OM_MODEL"):
            cmd.extend(["--model", os.environ["MO2OM_MODEL"]])
        env = dict(os.environ,JAVA_TOOL_OPTIONS="-XX:InvalidMethodsTestOption")
        result = subprocess.run(cmd, cwd=M.parent, env=env, capture_output=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(b"InvalidMethodsTestOption",result.stderr)
        self.assertFalse((self.work/"failed worker/output.json").exists())

    def test_hosted_preparation_and_intake_boundary(self):
        package = publication("monoembed")
        cmd = [sys.executable, "-B", M/"monoembed/scripts/prepare_project.py"]
        source = json.loads((package/"analysis/foodfrenzy/typeData.json").read_bytes())
        jobs = []
        for i in (0,1):
            out = self.work/f"hosted job {i}"
            subprocess.run([*cmd,"prepare","--package",package,"--out",out], cwd=M.parent,
                           capture_output=True, check=True)
            axis = json.loads((out/"axis.json").read_bytes())
            self.assertEqual([r["native_key"] for r in axis],
                             [f"foodfrenzy.{r['serviceName']}.{r['fullName']}" for r in source])
            jobs.append(json.loads((out/"HOSTED_PLAN.json").read_bytes()))
        self.assertNotEqual(jobs[0]["campaign_id"],jobs[1]["campaign_id"])
        self.assertEqual(jobs[0]["conditions"][0]["representation"],jobs[1]["conditions"][0]["representation"])
        # A real validated upload must never qualify as a returned fit.
        result = subprocess.run([HIERDEC, "-B", cmd[-1], "receive",
                                 "--package",package,"--out",out,"--return-file",out/"payload.zip"],
                                capture_output=True, cwd=M.parent)
        self.assertNotEqual(result.returncode,0)
        self.assertIn(b"return members",result.stderr)
        self.assertFalse((out/"native-result.json").exists())


if __name__ == "__main__":
    unittest.main()
