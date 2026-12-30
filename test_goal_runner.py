"""Synthetic goal-session tests: no external services or real model needed."""
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

from coding_workspace import CodingWorkspace
import goal_runner as gr


class FakeModel:
    def __init__(self, plan=None):
        self.plan = plan
        self.calls = []
    def __call__(self, *, system, prompt, max_tokens, thinking):
        self.calls.append((system, prompt, max_tokens, thinking))
        # Goal planner emits only fixed step names. AgentEngine receives its own
        # native planner and solver schemas on reason steps.
        if 'Allowed step names: outline' in system:
            return json.dumps({'steps': self.plan})
        if 'Return only JSON' in prompt and 'steps' in prompt and 'reason' in prompt and 'answer' not in prompt:
            return '{"steps":[{"kind":"reason","task":"Review the authorized goal"}]}'
        if 'evidence' in prompt.lower() or 'answer' in prompt.lower():
            return '{"answer":"The reviewed approach is to explain the local evidence only.","evidence":[],"uncertainties":[]}'
        return '{"steps":[{"kind":"reason","task":"Review the authorized goal"}]}'


class GoalRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='ark-goal-test-')
        self.base = Path(self.temp.name)
        self.ws = CodingWorkspace(self.base/'code')
        self.ws.create('demo', approved=True)
        p = self.ws.propose_edit('demo', 'main.py', 'MESSAGE = "sensitive synthetic project text"\n')
        self.ws.apply('demo', p['review_id'], approval=p['review_id'])
        self.root = self.base/'goals'
        self.runner = gr.GoalRunner(self.root, workspace_factory=lambda:self.ws,
            skills_lookup=lambda q,limit,max_chars:'synthetic local development skill')
        self.goal = 'Explain the source and give a simple improvement recommendation.'
        self.scope = gr.GoalScope(project='demo', file='main.py')
    def tearDown(self): self.temp.cleanup()

    def test_dry_plan_checkpoint_no_raw_goal_source(self):
        task = self.runner.plan(self.goal, scope=self.scope)
        self.assertEqual(task['status'], 'planned')
        self.assertEqual([s['kind'] for s in task['steps']], ['outline','inspect_project','read_file','reason','report'])
        path = self.root/'tasks'/(task['task_id']+'.json')
        text = path.read_text()
        self.assertNotIn(self.goal, text)
        self.assertNotIn('main.py', text)
        self.assertNotIn('sensitive synthetic project text', text)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(len(self.runner.list_tasks()),1)

    def test_checkpoint_resume_exact_scope_and_no_model(self):
        t = self.runner.plan(self.goal, scope=self.scope)
        ident = t['task_id']
        a = self.runner.resume(ident,self.goal,scope=self.scope,max_steps=2)
        self.assertEqual(a['task']['status'],'paused')
        self.assertEqual([s['status'] for s in a['task']['steps']],['done','done','pending','pending','pending'])
        with self.assertRaisesRegex(gr.GoalError,'Original owner goal'):
            self.runner.resume(ident,'Different goal',scope=self.scope)
        with self.assertRaisesRegex(gr.GoalError,'Original owner goal'):
            self.runner.resume(ident,self.goal,scope=gr.GoalScope(project='demo'))
        b = self.runner.resume(ident,self.goal,scope=self.scope)
        self.assertEqual(b['task']['status'],'paused')
        self.assertIn('Resume using the trusted local model', b['outputs'][-1]['message'])
        self.assertNotIn('sensitive synthetic project text',str(b['outputs']))
        def reason(question,callback,**kwargs):
            self.assertIn('read_file',kwargs['context'])
            self.assertIsNone(kwargs['tools'])
            self.assertEqual(kwargs['grants'],())
            self.assertEqual(kwargs['mode'],'fast')
            return {'answer':'A local-only source explanation.', 'status':'complete'}
        with patch('agent_engine.run_agent',side_effect=reason):
            c = self.runner.resume(ident,self.goal,scope=self.scope,model=FakeModel())
        self.assertEqual(c['task']['status'],'complete')
        self.assertEqual(c['task']['model_calls'],2)
        self.assertIn('A local-only source explanation.',str(c['outputs']))
        raw = (self.root/'tasks'/(ident+'.json')).read_text()
        self.assertNotIn('A local-only source explanation.',raw)
        self.assertNotIn('sensitive synthetic project text',raw)
        self.assertNotIn('main.py',raw)

    def test_model_plan_schema_and_forbidden_tool_fallback(self):
        model = FakeModel(['outline','read_file','reason','report'])
        out = self.runner.plan(self.goal,scope=self.scope,model=model)
        self.assertEqual(out['plan_source'],'local_model')
        self.assertEqual(out['model_calls'],1)
        self.assertEqual(len(model.calls),1)
        model = FakeModel(['outline','shell','reason','report'])
        out = self.runner.plan(self.goal,scope=self.scope,model=model)
        self.assertEqual(out['plan_source'],'fallback')
        self.assertNotIn('shell',[s['kind'] for s in out['steps']])
        model = FakeModel(['outline','read_file','reason','report'])
        out = self.runner.plan('Explain local Python concepts.',model=model)
        self.assertEqual(out['plan_source'],'fallback')
        self.assertNotIn('read_file',[s['kind'] for s in out['steps']])

    def test_action_and_external_requests_pause_never_execute(self):
        model = FakeModel(['outline','reason','report'])
        action = 'Send a message to everyone and write a new file.'
        t = self.runner.plan(action,model=model)
        self.assertEqual(t['plan_source'],'fallback')
        self.assertEqual(t['steps'][-1]['kind'],'approval')
        with patch('agent_engine.run_agent',return_value={'answer':'Draft only.', 'status':'complete'}):
            r = self.runner.resume(t['task_id'],action,model=model)
        self.assertEqual(r['task']['status'],'needs_owner_action')
        self.assertTrue(any('cannot perform edits' in str(o) for o in r['outputs']))
        resumed = self.runner.resume(t['task_id'],action,model=model)
        self.assertEqual(resumed['outputs'],[])
        ext = 'Search the web for live market data.'
        t2 = self.runner.plan(ext)
        self.assertEqual(t2['steps'][-1]['kind'],'clarify')
        with patch('agent_engine.run_agent',return_value={'answer':'No external data was fetched.', 'status':'complete'}):
            r2 = self.runner.resume(t2['task_id'],ext,model=model)
        self.assertEqual(r2['task']['status'],'needs_clarification')

    def test_cancel_is_terminal(self):
        t = self.runner.plan(self.goal,scope=self.scope)
        self.runner.cancel(t['task_id'])
        out = self.runner.resume(t['task_id'],self.goal,scope=self.scope,model=FakeModel())
        self.assertEqual(out['task']['status'],'cancelled')
        self.assertEqual(out['outputs'],[])

    def test_changed_project_evidence_fails_closed(self):
        t = self.runner.plan(self.goal,scope=self.scope)
        self.runner.resume(t['task_id'],self.goal,scope=self.scope,max_steps=3)
        p = self.ws.propose_edit('demo','main.py','MESSAGE = "new version"\n')
        self.ws.apply('demo',p['review_id'],approval=p['review_id'])
        with patch('agent_engine.run_agent') as run:
            r = self.runner.resume(t['task_id'],self.goal,scope=self.scope,model=FakeModel())
        run.assert_not_called()
        self.assertEqual(r['task']['status'],'failed')

    def test_reject_secret_and_invalid_scope(self):
        with self.assertRaisesRegex(gr.GoalError,'credential'):
            self.runner.plan('Use API_key=sk-'+'A'*30)
        with self.assertRaises(gr.GoalError):
            gr.GoalScope(file='main.py')
        with self.assertRaises(RuntimeError):
            gr.GoalScope(project='demo',file='../outside.py')
        with self.assertRaises(gr.GoalError):
            self.runner.plan('x'*1001)
        t = self.runner.plan('Normal question.')
        with self.assertRaises(gr.GoalError):
            self.runner.resume(t['task_id'],'Normal question.',max_steps=6)

    def test_skills_is_opt_in_only(self):
        t = self.runner.plan('Explain testing concepts.',scope=gr.GoalScope(skills=True))
        a = self.runner.resume(t['task_id'],'Explain testing concepts.',scope=gr.GoalScope(skills=True),max_steps=2)
        self.assertNotIn('synthetic local development skill',str(a['outputs']))
        self.assertIn('observation_digest', str(a['outputs']))
        raw = (self.root/'tasks'/(t['task_id']+'.json')).read_text()
        self.assertNotIn('synthetic local development skill',raw)

    def test_checkpoint_tampered_plan_forbidden(self):
        t = self.runner.plan('Explain code.')
        p = self.root/'tasks'/(t['task_id']+'.json')
        data = json.loads(p.read_text()); data['steps'][1]['kind']='exec'; p.write_text(json.dumps(data))
        with self.assertRaises(gr.GoalError): self.runner.status(t['task_id'])

    def test_failed_reason_is_not_reported_complete(self):
        goal = 'Explain an idea.'; t = self.runner.plan(goal)
        with patch('agent_engine.run_agent',return_value={'answer':'Only partial evidence.', 'status':'partial'}):
            r = self.runner.resume(t['task_id'],goal,model=FakeModel())
        self.assertEqual(r['task']['status'],'paused')
        self.assertEqual(r['outputs'][-1]['status'],'partial')
        self.assertNotEqual(r['task']['steps'][-1]['status'],'done')

    def test_injected_local_model_end_to_end_with_real_agent_engine(self):
        goal = 'Explain a for loop.'
        model = FakeModel(['outline','reason','report'])
        t = self.runner.plan(goal,model=model)
        self.assertTrue(model.calls[0][0].endswith('Role: goal_planner.'))
        r = self.runner.resume(t['task_id'],goal,model=model)
        self.assertEqual(r['task']['status'],'complete')
        self.assertTrue(any('reviewed approach' in item.get('answer','') for item in r['outputs']))
        self.assertLessEqual(len(model.calls),3)

    def test_model_lock_refuses_simultaneous(self):
        with self.runner._lock('model',nonblocking=True):
            with self.assertRaisesRegex(gr.GoalError,'already active'):
                self.runner.plan(self.goal,model=FakeModel(['outline','reason','report']))

if __name__ == '__main__': unittest.main(verbosity=2)
