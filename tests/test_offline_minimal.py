"""Isolation/output contracts for the small offline audit patch; synthetic only."""
import ast
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from offline_fixtures import synthetic_repository,CLI_GUARD
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from offline_lineage import verify_chain


class MinimalAuditTests(unittest.TestCase):
    def test_plain_and_enveloped_cli_are_read_only_and_match_synthetic_ledger(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);synthetic_repository(root);outputs=[]
            for flags in [[],['--envelope']]:
                result=subprocess.run([sys.executable,'-B','-c',CLI_GUARD,str(ROOT/'scripts/offline_reliability.py'),'--root',str(root),*flags],cwd=ROOT,capture_output=True,text=True,timeout=30)
                self.assertEqual(result.returncode,0,result.stderr);outputs.append(json.loads(result.stdout))
            plain,envelope=outputs;self.assertEqual(plain,envelope['payload']);self.assertEqual(plain['baseline']['net_pnl'],1.664)
            self.assertEqual(verify_chain([envelope])['reports'],1);self.assertEqual(len(plain['population_source_ids']),1)
            self.assertIn('unpriced_future_exit_fee_cap',plain['deadline_inventory_bounds']['rows'][0])
            # No observations is missing coverage, not a hidden exception/filled quote.
            (root/'data/observations/synthetic.jsonl').write_text('')
            result=subprocess.run([sys.executable,'-B','-c',CLI_GUARD,str(ROOT/'scripts/offline_reliability.py'),'--root',str(root)],cwd=ROOT,capture_output=True,text=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stderr);self.assertEqual(json.loads(result.stdout)['baseline']['net_pnl'],1.664)

    def test_source_fills_after_archive_end_cannot_enter_retrospective_pnl(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);synthetic_repository(root);path=root/'data/state.json';state=json.loads(path.read_text())
            state['trades'][0]['fills'][-1]['at']='2027-01-01T00:00:00Z';path.write_text(json.dumps(state))
            result=subprocess.run([sys.executable,'-B','-c',CLI_GUARD,str(ROOT/'scripts/offline_reliability.py'),'--root',str(root)],cwd=ROOT,capture_output=True,text=True,timeout=30)
            self.assertNotEqual(result.returncode,0);self.assertIn('archive/creation clock',result.stderr)

    def test_cached_cost_cannot_remove_a_recorded_funded_deadline_row(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);synthetic_repository(root);path=root/'data/state.json';state=json.loads(path.read_text())
            state['trades'][0]['cost']=0;path.write_text(json.dumps(state))
            result=subprocess.run([sys.executable,'-B','-c',CLI_GUARD,str(ROOT/'scripts/offline_reliability.py'),'--root',str(root)],cwd=ROOT,capture_output=True,text=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stderr);report=json.loads(result.stdout)
            self.assertEqual(report['baseline']['funded'],1);self.assertEqual(len(report['deadline_inventory_bounds']['rows']),1)

    def test_minimal_production_modules_have_no_app_collector_or_network_import(self):
        forbidden={'collect','requests','urllib','http','socket','subprocess','offline_balanced','historical_adapter','offline_source_exit','offline_acceptance','offline_uncertainty'}
        for name in ['offline_reliability','offline_accounting','offline_evidence','offline_bounds','offline_lineage']:
            tree=ast.parse((ROOT/'scripts'/(name+'.py')).read_text())
            for node in ast.walk(tree):
                names=[a.name for a in node.names] if isinstance(node,ast.Import) else [node.module or ''] if isinstance(node,ast.ImportFrom) else []
                self.assertFalse({x.split('.')[0] for x in names}&forbidden,name)

    def test_duplicate_json_and_nonfinite_input_fail_before_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);synthetic_repository(root)
            for relative in ['data/state.json','data/config.json','data/observations/synthetic.jsonl']:
                path=root/relative;raw=path.read_text()
                for replacement in ['{"ambiguous":1,"ambiguous":2,','{"ambiguous":NaN,','{"ambiguous":1e999,','{"ambiguous":1e-999,']:
                    path.write_text(raw.replace('{',replacement,1))
                    result=subprocess.run([sys.executable,'-B','-c',CLI_GUARD,str(ROOT/'scripts/offline_reliability.py'),'--root',str(root)],cwd=ROOT,capture_output=True,text=True,timeout=30)
                    self.assertNotEqual(result.returncode,0,(relative,result.stdout))
                    self.assertEqual(result.stdout,'')
                path.write_text(raw)

if __name__=='__main__':unittest.main()
