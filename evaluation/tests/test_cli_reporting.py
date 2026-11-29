import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from mono2micro_eval.engine import evaluate
from mono2micro_eval.reporting import report_only
from mono2micro_eval.contracts import PreflightError
from mono2micro_eval.wide import export_wide

ROOT=Path(__file__).resolve().parents[1]

class IntegrationTests(unittest.TestCase):
    def test_malformed_wide_manifest_creates_no_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder/'manifest.json').write_text('[]')
            with self.assertRaisesRegex(PreflightError, 'manifest.json must contain an object'):
                export_wide(folder, folder/'wide')
            self.assertFalse((folder/'wide').exists())

    def test_unregistered_method_and_unsupported_reader_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            request, path = self.request(folder)
            run = request['runs'][0]
            run['method_id'] = 'unknown'
            path.write_text(json.dumps(request))
            out = folder/'packet'
            with self.assertRaisesRegex(PreflightError, 'UNSUPPORTED_METHOD: unknown'):
                evaluate(path, out)
            self.assertFalse(out.exists())
            run.update(method_id='msextractor', native_format_id='unregistered-format')
            path.write_text(json.dumps(request))
            self.assertEqual(evaluate(path, out), 0)
            raw = (out/'manifest.json').read_bytes()
            packet = json.loads(raw)
            self.assertEqual(packet['processing_state'], 'COMPLETED')
            self.assertEqual(packet['result_count'], 0)
            self.assertEqual(packet['findings'][0]['reason_code'], 'UNSUPPORTED_NATIVE_FORMAT')
            with self.assertRaisesRegex(PreflightError, 'OUTPUT_ALREADY_EXISTS'):
                evaluate(path, out)
            self.assertEqual((out/'manifest.json').read_bytes(), raw)

    def test_renderer_failure_writes_rejectable_failure_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _, path = self.request(folder)
            out = folder/'packet'
            with patch('mono2micro_eval.alignment_reporting.render_alignment', side_effect=RuntimeError('renderer')):
                with self.assertRaisesRegex(RuntimeError, 'renderer'):
                    evaluate(path, out)
            packet = json.loads((out/'manifest.json').read_bytes())
            self.assertEqual((packet['processing_state'], packet['failure_type']), ('INTERRUPTED', 'RuntimeError'))
            self.assertFalse((out/'report.html').exists())
            with self.assertRaisesRegex(PreflightError, 'PACKET_NOT_COMPLETED'):
                export_wide(out, folder/'wide')

    def test_preserved_axis_ordinary_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);request,path=self.request(folder)
            axis={'schema_version':'mono2micro_native_axis_v1','source_snapshot_id':'fixture:orchard-17','rows':[{'ordinal':i,'native_key':f'native-{i}','canonical_id':f'tree:{name}'} for i,name in enumerate('ABCD')]}
            (folder/'axis.json').write_text(json.dumps(axis),encoding='utf-8')
            assignment={'level':'class','partitions':[{'name':'fruit','classes':['native-0','native-1']},{'name':'water','classes':['native-2','native-3']}]}
            (folder/'assignment.json').write_text(json.dumps(assignment),encoding='utf-8')
            request['runs'][0]['binding']={'kind':'preserved-axis-v1','artifact':{'path':'axis.json'}};request['runs'][0]['artifacts']['assignment']={'path':'assignment.json'}
            path.write_text(json.dumps(request),encoding='utf-8');out=folder/'packet';self.assertEqual(evaluate(path,out),0)
            self.assertEqual(next(r for r in self.rows(out) if r['family']=='ARI')['value'],1)

    def request(self, folder):
        request=json.loads((ROOT/'manifests/ordinary-example-static-v1_3.json').read_bytes())
        for project in request['projects']:
            for key in ('evidence','reference'):
                project[key]['path']=str((ROOT/'manifests'/project[key]['path']).resolve())
        request['runs'][0]['artifacts']['assignment']['path']=str(ROOT/'tests/fixtures/ordinary-assignment.json')
        path=folder/'request.json';path.write_text(json.dumps(request),encoding='utf-8')
        return request,path

    def rows(self, out):
        return [json.loads(x) for x in (out/'results.jsonl').read_text(encoding='utf-8').splitlines()]

    def test_ordinary_manifest_and_fixed_reference_without_legacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);request,path=self.request(folder);out=folder/'packet'
            self.assertNotIn('r10',request)
            self.assertEqual(evaluate(path,out),0)
            rows=self.rows(out)
            self.assertEqual(len(rows),10);self.assertTrue(all(r['status']=='VALUE' for r in rows))
            self.assertEqual(next(r for r in rows if r['family']=='ARI')['value'],1)
            with patch('mono2micro_eval.engine.evidence.load',side_effect=AssertionError('Report must not load evidence')):
                report_only(out,folder/'again.html')
            self.assertEqual((out/'report.html').read_bytes(),(folder/'again.html').read_bytes())

    def test_completed_with_invalid_findings_remains_renderable(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);request,path=self.request(folder)
            bad=copy.deepcopy(request['runs'][0]);bad['run_id']='broken-run';bad['condition']='<script>alert(1)</script>'
            assignment={'level':'class','partitions':[{'name':'x','classes':['tree:A','tree:B','tree:C','tree:D']},{'name':'y','classes':['tree:A']}]}
            (folder/'bad.json').write_text(json.dumps(assignment),encoding='utf-8');bad['artifacts']['assignment']={'path':'bad.json'}
            request['runs'].append(bad);path.write_text(json.dumps(request),encoding='utf-8');out=folder/'packet'
            self.assertEqual(evaluate(path,out),3)
            manifest=json.loads((out/'manifest.json').read_bytes());self.assertEqual(manifest['processing_state'],'COMPLETED')
            self.assertTrue(any(r['status']=='VALUE' for r in self.rows(out)));self.assertTrue(any(r['status']=='INVALID' for r in self.rows(out)))
            report_only(out,folder/'review.html');html=(folder/'review.html').read_text(encoding='utf-8')
            self.assertNotIn('<script>alert(1)</script>',html);self.assertIn('&lt;script&gt;',html)

    def test_internal_failure_does_not_write_completed_packet(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);_,path=self.request(folder);out=folder/'packet'
            with patch('mono2micro_eval.engine.structural',side_effect=RuntimeError('Injected kernel bug')):
                with self.assertRaises(RuntimeError):evaluate(path,out)
            self.assertEqual(json.loads((out/'manifest.json').read_bytes())['processing_state'],'INTERRUPTED')

    def test_missing_graph_does_not_block_lexical_or_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);request,path=self.request(folder)
            data=json.loads((ROOT/'tests/fixtures/ordinary-evidence.json').read_bytes());data['graphs']={};data['operations'][0]['signature_known']=False
            (folder/'evidence.json').write_text(json.dumps(data),encoding='utf-8');request['projects'][0]['evidence']={'path':'evidence.json'};path.write_text(json.dumps(request),encoding='utf-8')
            out=folder/'packet';self.assertEqual(evaluate(path,out),0);rows=self.rows(out);by={r['family']:r for r in rows}
            self.assertEqual(by['SM']['status'],'UNAVAILABLE');self.assertEqual(by['CHM']['status'],'UNAVAILABLE');self.assertEqual(by['CHD']['status'],'VALUE');self.assertEqual(by['ARI']['status'],'VALUE')

if __name__=='__main__':unittest.main()
