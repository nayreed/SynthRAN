"""Platform delivery and routing regressions, independent of campaign code."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
import subprocess
import sys
import shutil
from datetime import datetime, timedelta, timezone

from synthran.deployment_state import content_hash
from synthran.execution.authority import require_fresh
from synthran.execution.evidence import attest_delivery
from synthran.execution.path import build_reader_path_plan
from synthran.execution.route import RouteBinding
from tools.check_reader_path_plan import executions, service


class PathPlanTests(unittest.TestCase):
    def test_shared_ue_is_one_path_with_both_readers(self):
        plan = build_reader_path_plan(executions(shared=True), service()[1])
        self.assertEqual(len(plan['paths']), 1)
        self.assertEqual(plan['paths'][0]['reader_ids'], ['reader-0', 'reader-1'])
        self.assertFalse(plan['paths'][0]['activation']['verified'])

    def test_order_does_not_select_ue(self):
        graph = executions()
        graph['readers'].reverse()
        graph['execution_hash'] = content_hash({k: v for k,v in graph.items() if k != 'execution_hash'})
        plan = build_reader_path_plan(graph, service()[1])
        self.assertEqual({p['ue_device']: p['source']['address'] for p in plan['paths']},
                         {'uesim01': '12.1.1.11', 'uesim02': '14.1.1.11'})

    def test_tampered_authorities_are_rejected(self):
        for part in ('execution', 'service'):
            graph, endpoint = executions(), service()[1]
            if part == 'execution': graph['readers'][0]['live']['address'] = '192.0.2.1'
            else: endpoint['endpoint']['address'] = '192.0.2.1'
            with self.assertRaises(ValueError): build_reader_path_plan(graph, endpoint)

    def test_duplicates_and_conflicting_sessions_rejected(self):
        for change in ('duplicate', 'conflict'):
            graph = executions(shared=True)
            if change == 'duplicate': graph['readers'][1]['reader_id'] = 'reader-0'
            else: graph['readers'][1]['live']['address'] = '192.0.2.3'
            graph['execution_hash'] = content_hash({k:v for k,v in graph.items() if k != 'execution_hash'})
            with self.assertRaises(ValueError): build_reader_path_plan(graph, service()[1])

    def test_freshness_has_no_timezone_or_future_escape(self):
        now = datetime.now(timezone.utc)
        require_fresh(now.isoformat(), now=now)
        for stamp in ('bad', None, now.replace(tzinfo=None).isoformat(),
                      (now-timedelta(seconds=121)).isoformat(), (now+timedelta(seconds=1)).isoformat()):
            with self.assertRaises(ValueError): require_fresh(stamp, now=now)


def fixture():
    plan = build_reader_path_plan(executions(shared=True), service()[1])
    path = plan['paths'][0]
    events = [{'event_id':'sample-1', 'device':'tag-1', 'reader_id':'reader-0',
               'topic':'synthran/tag-1', 'payload_sha256':'abc'}]
    publishers = [
        {'record_type':'session', 'path_id':path['path_id'], 'run_id':'run-1',
         'client_id':'sr-client', 'bind_address':path['source']['address'],
         'socket_source':[path['source']['address'], 45123],
         'socket_peer':[path['destination']['address'],1883]},
        {'record_type':'publish','path_id':path['path_id'],'run_id':'run-1',
         'event_id':'sample-1','reader_id':'reader-0','accepted':True,'payload_sha256':'abc'}]
    receipts = [{'record_type':'receipt', 'event_id':'sample-1','device':'tag-1',
                 'topic':'synthran/tag-1','payload_sha256':'abc','retained':False}]
    connections = 'New client connected from 12.1.1.11:45123 as sr-client (p2, c1, k60).'
    snapshot = {'route':[{'dev':'wwan0'}]}
    routes = {path['path_id']:{'path':path,'status':'active','after':snapshot,'post_publish':copy.deepcopy(snapshot)}}
    return [plan,events,publishers,receipts,connections,routes]


class EvidenceTests(unittest.TestCase):
    def test_complete_lineage(self):
        result = attest_delivery(*fixture())
        self.assertEqual(result['status'], 'verified-delivery')
        self.assertEqual(result['lineage'][0]['ue_device'], 'qhat01')

    def test_source_binding_without_remote_evidence_fails(self):
        values = fixture(); values[4] = ''
        with self.assertRaises(ValueError): attest_delivery(*values)

    def test_wrong_source_port_address_client_payload_or_reader_fails(self):
        for label in ('port','address','client','payload','reader','route','session','receipt','empty'):
            with self.subTest(label=label):
                values = fixture()
                if label == 'port': values[4] = values[4].replace('45123','45124')
                if label == 'address': values[4] = values[4].replace('12.1.1.11','10.244.0.1')
                if label == 'client': values[4] = values[4].replace('sr-client','sr-other')
                if label == 'payload': values[3][0]['payload_sha256']='other'
                if label == 'reader': values[2][1]['reader_id']='reader-1'
                if label == 'route': next(iter(values[5].values()))['post_publish']['route'][0]['dev']='eth0'
                if label == 'session': values[2][1]['run_id']='older'
                if label == 'receipt': values[3]=[]
                if label == 'empty': values[1]=[]
                with self.assertRaises(ValueError): attest_delivery(*values)


class FakeKernel:
    def __init__(self, native=False):
        self.native=native; self.rules=[]; self.routes=[]; self.mutations=[]
    def __call__(self, argv):
        args = argv[1:]
        if args[:2] == ['-j','-4']:
            command=args[2:]
            if command[:2] == ['addr','show']: return json.dumps([{'addr_info':[{'local':'12.1.1.11'}]}])
            if command[:2] == ['route','get']:
                return json.dumps([{'dev':'wwan0' if self.native or (self.routes and self.rules) else 'eth0'}])
            if command[:2] == ['rule','show']: return json.dumps(self.rules)
            if command[:2] == ['route','show']: return json.dumps(self.routes)
        if args[:3] == ['-j','-s','link']: return '[]'
        if args[0] == '-4':
            kind, action, *rest=args[1:]; self.mutations.append(args)
            table=int(rest[rest.index('table')+1])
            target=self.routes if kind=='route' else self.rules
            if action == 'add':
                target.append({'table':table, **({'priority':int(rest[rest.index('priority')+1])} if kind=='rule' else {'dev':'wwan0'})})
            else: target[:]=[r for r in target if r['table'] != table]
            return ''
        raise AssertionError(argv)


class RouteTests(unittest.TestCase):
    def test_activate_and_reverse_cleanup_only_acquired_resources(self):
        with tempfile.TemporaryDirectory() as tmp:
            kernel=FakeKernel(); kernel.rules=[{'priority':100,'table':10000}]
            # Existing routing slots belong to someone else and must survive.
            original=copy.deepcopy(kernel.rules)
            path=fixture()[0]['paths'][0]
            binding=RouteBinding(path,Path(tmp)/'route.json',run=kernel)
            state=binding.activate()
            self.assertEqual(state['status'],'active')
            self.assertEqual(state['created'][1][3],'101')
            binding.cleanup()
            self.assertEqual(kernel.rules,original)
            self.assertEqual(kernel.routes,[])
            self.assertEqual([row[1:3] for row in kernel.mutations],
                             [['route','add'],['rule','add'],['rule','del'],['route','del']])

    def test_native_route_is_not_owned_or_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            kernel=FakeKernel(native=True)
            binding=RouteBinding(fixture()[0]['paths'][0],Path(tmp)/'route.json',run=kernel)
            binding.activate(); binding.cleanup()
            self.assertEqual(kernel.mutations,[])

    def test_changed_or_interrupted_ownership_fails_closed(self):
        for pending in (False,True):
            with tempfile.TemporaryDirectory() as tmp:
                kernel=FakeKernel(); path=Path(tmp)/'route.json'
                binding=RouteBinding(fixture()[0]['paths'][0],path,run=kernel)
                state=binding.activate()
                if pending:
                    state['pending']=['rule','add']; path.write_text(json.dumps(state))
                else: kernel.rules[0]['priority']=999
                before=len(kernel.mutations)
                with self.assertRaises(ValueError): binding.cleanup()
                self.assertEqual(len(kernel.mutations),before)



class RuntimeClosureTests(unittest.TestCase):
    def test_staged_publisher_imports_without_model_or_yaml(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(__file__).resolve().parents[1]
            for relative in ('__init__.py','cli.py','workload/__init__.py','workload/replay.py','workload/bundle.py','workload/cleanup.py'):
                target=Path(tmp)/'synthran'/relative
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(root/'synthran'/relative,target)
            result=subprocess.run([sys.executable,'-S','-c','from synthran.workload.replay import replay, collect; from synthran.workload.bundle import read_events'],cwd=tmp,text=True,capture_output=True)
            self.assertEqual(result.returncode,0,result.stderr)

if __name__ == '__main__': unittest.main()
