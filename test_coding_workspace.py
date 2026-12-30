"""Synthetic regression tests for ARK private coding workspace (no Docker required)."""
from pathlib import Path
import os
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import coding_workspace as cw


class CodingWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='ark-code-test-')
        self.root = Path(self.tmp.name) / 'private'
        self.ws = cw.CodingWorkspace(self.root)
        self.project = 'hello'
        self.initial = self.ws.create(self.project, approved=True)['version']

    def tearDown(self):
        self.tmp.cleanup()

    def apply_text(self, path='main.py', text='print("hello")\n'):
        p = self.ws.propose_edit(self.project, path, text)
        return self.ws.apply(self.project, p['review_id'], approval=p['review_id'])['version']

    def test_owner_creation_and_exact_approval(self):
        with self.assertRaises(PermissionError):
            self.ws.create('another')
        p = self.ws.propose_edit(self.project, 'main.py', 'print("hello")\n')
        self.assertEqual(p['status'], 'proposed_only')
        self.assertIn('+print("hello")', p['diff'])
        self.assertEqual(self.ws.inspect(self.project)['files'], [])
        with self.assertRaises(PermissionError):
            self.ws.apply(self.project, p['review_id'])
        with self.assertRaises(PermissionError):
            self.ws.apply(self.project, p['review_id'], approval='0'*64)
        # Owner explicitly approved this exact proposal; only now materialize code.
        result = self.ws.apply(self.project, p['review_id'], approval=p['review_id'])
        self.assertEqual(result['status'], 'applied')
        self.assertEqual(self.ws.read(self.project, 'main.py')['content'], 'print("hello")\n')
        self.assertEqual(self.ws.read_version(self.project, self.initial)['files'], {})
        self.assertEqual(self.ws.read_version(self.project, result['version'])['files']['main.py'], 'print("hello")\n')
        self.assertEqual(self.ws.list_projects(), ['hello'])

    def test_stale_version_before_proposal_creation(self):
        old = self.apply_text(text='value = 1\n')
        self.assertEqual(self.ws.read(self.project, 'main.py')['version'], old)
        new = self.apply_text(text='value = 2\n')
        with self.assertRaisesRegex(cw.WorkspaceError, 'changed since'):
            self.ws.propose_edit(self.project, 'main.py', 'value = 3\n', expected_version=old)
        proposal = self.ws.propose_edit(self.project, 'main.py', 'value = 3\n', expected_version=new)
        self.assertEqual(proposal['base'], new)

    def test_stale_proposals_and_reviewed_rollback(self):
        v1 = self.apply_text(text='value = 1\n')
        p = self.ws.propose_edit(self.project, 'main.py', 'value = 2\n')
        v2 = self.apply_text('other.py', 'value = 3\n')
        self.assertNotEqual(v1, v2)
        with self.assertRaisesRegex(cw.WorkspaceError, 'stale'):
            self.ws.apply(self.project, p['review_id'], approval=p['review_id'])
        with self.assertRaisesRegex(cw.WorkspaceError, 'stale'):
            self.ws.review(self.project, p['review_id'])
        rollback = self.ws.propose_rollback(self.project, v1)
        self.assertEqual(rollback['operation'], 'rollback')
        self.assertIn('-value = 3', rollback['diff'])
        self.assertEqual(self.ws.inspect(self.project)['version'], v2)
        with self.assertRaises(PermissionError):
            self.ws.apply(self.project, rollback['review_id'], approval=v1)
        final = self.ws.apply(self.project, rollback['review_id'], approval=rollback['review_id'])
        self.assertEqual(final['version'], v1)
        self.assertEqual(self.ws.read(self.project, 'main.py')['content'], 'value = 1\n')
        self.assertIn(v2, [v['version'] for v in self.ws.history(self.project)['versions']])
        with self.assertRaises(cw.WorkspaceError):
            self.ws.read(self.project, 'other.py')

    def test_safe_path_secret_and_size_validation(self):
        for path in ('../outside.py', '/etc/passwd.py', 'C:\\x.py', '.env', 'folder/.hidden.py',
                     'folder//x.py', 'secret.json', 'credentials/data.json', 'a/key.pem',
                     'some.zip', 'folder/../test.py', 'token.txt'):
            with self.subTest(path=path), self.assertRaises(cw.WorkspaceError):
                self.ws.propose_edit(self.project, path, 'x')
        for content in ('password = "a-long-secret-password"\n', '-----BEGIN PRIVATE KEY-----\n',
                        'token = "ghp_' + 'A'*30 + '"', 'x\x00', 'a' * (cw.MAX_FILE + 1)):
            with self.assertRaises(cw.WorkspaceError):
                self.ws.propose_edit(self.project, 'valid.py', content)
        self.apply_text('mypkg/__init__.py', 'VALUE = 1\n')
        self.assertEqual(self.ws.read(self.project, 'mypkg/__init__.py')['content'], 'VALUE = 1\n')

    def test_symlinks_hardlinks_nonregular_fail_closed(self):
        files = self.root / 'projects' / self.project / 'files'
        outside = Path(self.tmp.name) / 'outside.py'
        outside.write_text('private content')
        link = files / 'link.py'; link.symlink_to(outside)
        with self.assertRaises(cw.WorkspaceError):
            self.ws.inspect(self.project)
        link.unlink()
        hard = files / 'hard.py'; os.link(outside, hard)
        with self.assertRaises(cw.WorkspaceError):
            self.ws.inspect(self.project)
        hard.unlink()
        pipe = files / 'pipe.py'; os.mkfifo(pipe)
        with self.assertRaises(cw.WorkspaceError):
            self.ws.inspect(self.project)
        pipe.unlink()
        directory = files / 'linkfolder'; directory.symlink_to(Path(self.tmp.name), target_is_directory=True)
        with self.assertRaises(cw.WorkspaceError):
            self.ws.inspect(self.project)

    def test_proposal_tampering_and_revision_integrity(self):
        p = self.ws.propose_edit(self.project, 'x.py', 'value=1\n')
        proposal = self.root / 'projects' / self.project / 'proposals' / (p['review_id'] + '.json')
        value = json.loads(proposal.read_text()); value['changes']['x.py'] = 'value=2\n'; proposal.write_text(json.dumps(value))
        with self.assertRaisesRegex(cw.WorkspaceError, 'integrity'):
            self.ws.apply(self.project, p['review_id'], approval=p['review_id'])
        self.assertEqual(self.ws.inspect(self.project)['version'], self.initial)
        version = self.root / 'projects' / self.project / 'versions' / (self.initial + '.json')
        version.write_text('{"x.py":"value=2"}')
        with self.assertRaisesRegex(cw.WorkspaceError, 'integrity'):
            self.ws.read_version(self.project, self.initial)

    def test_rollback_if_postwrite_verification_fails(self):
        original = self.apply_text(text='value=1\n')
        p = self.ws.propose_edit(self.project, 'main.py', 'value=2\n')
        real_scan = cw._scan
        calls = 0
        def fail_second_scan(path):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise cw.WorkspaceError('simulated post-write failure')
            return real_scan(path)
        with patch.object(cw, '_scan', side_effect=fail_second_scan):
            with self.assertRaisesRegex(cw.WorkspaceError, 'simulated'):
                self.ws.apply(self.project, p['review_id'], approval=p['review_id'])
        self.assertEqual(self.ws.inspect(self.project)['version'], original)
        self.assertEqual(self.ws.read(self.project, 'main.py')['content'], 'value=1\n')

    def test_isolated_reviewed_snapshot_and_no_host_fallback(self):
        version = self.apply_text('test_math.py', 'import unittest\nclass T(unittest.TestCase):\n    def test_two(self): self.assertEqual(1+1, 2)\n')
        with self.assertRaises(PermissionError):
            self.ws.run_tests(self.project, version)
        with patch.object(cw.shutil, 'which', return_value=None):
            with self.assertRaisesRegex(cw.WorkspaceError, 'refusing to execute tests on the host'):
                self.ws.run_tests(self.project, version, approval=version)
        with self.assertRaisesRegex(cw.WorkspaceError, 'no test_'):
            self.ws.run_tests(self.project, self.initial, approval=self.initial)
        # Deliberately change the live tree; execution must still mount the exact prior snapshot.
        self.apply_text('test_math.py', 'raise RuntimeError("do not run this new live source")\n')
        def fake_executor(name, snapshot, timeout):
            command = cw.docker_test_command(name, snapshot)
            self.assertIn('--network=none', command)
            self.assertIn('--read-only', command)
            self.assertIn('--cap-drop=ALL', command)
            self.assertIn('--memory=384m', command)
            self.assertIn('--memory-swap=384m', command)
            self.assertIn('--pids-limit=64', command)
            self.assertIn('--pull=never', command)
            self.assertIn('--user=65534:65534', command)
            self.assertIn('--tmpfs', command)
            mounts = [x for x in command if x.startswith('type=bind,')]
            self.assertEqual(len(mounts), 1)
            self.assertIn('target=/work,readonly', mounts[0])
            self.assertNotIn('docker.sock', ' '.join(command))
            self.assertNotIn('--privileged', command)
            self.assertNotIn('-v /', ' '.join(command))
            self.assertIn('assertEqual(1+1, 2)', (snapshot / 'test_math.py').read_text())
            self.assertEqual((snapshot / 'test_math.py').stat().st_mode & 0o777, 0o444)
            self.assertEqual(snapshot.stat().st_mode & 0o777, 0o555)
            self.assertEqual(timeout, 20)
            return {'returncode': 0, 'passed': True, 'timed_out': False, 'output_truncated': False, 'reported_tests': 1, 'output': 'mock executor, NOT live Docker'}
        with patch.object(cw.shutil, 'which', return_value='/usr/bin/docker'), patch.object(cw, '_execute_docker', side_effect=fake_executor):
            result = self.ws.run_tests(self.project, version, approval=version, timeout=20)
        self.assertEqual(result['version'], version)
        self.assertTrue(result['passed'])
        self.assertFalse((self.ws.runs / result['run_id'] / 'input').exists())
        self.assertTrue((self.ws.runs / result['run_id'] / 'result.json').is_file())

    def test_file_delete_is_proposal_and_no_newline_diff(self):
        self.apply_text('x.py', 'x = 1')
        p = self.ws.propose_edit(self.project, 'x.py', None)
        self.assertIn('No newline at end of file', p['diff'])
        self.assertEqual(self.ws.read(self.project, 'x.py')['content'], 'x = 1')
        self.ws.apply(self.project, p['review_id'], approval=p['review_id'])
        self.assertEqual(self.ws.inspect(self.project)['files'], [])
        p = self.ws.propose_edit(self.project, 'empty.py', '')
        self.assertIn('empty file change', p['diff'])
        self.ws.apply(self.project, p['review_id'], approval=p['review_id'])
        self.assertEqual(self.ws.read(self.project, 'empty.py')['content'], '')

    def test_cli_owner_workflow(self):
        # Copy only the CLI source into a private temp root; exercise real command entry point.
        cli = Path(self.tmp.name) / 'coding_workspace.py'
        cli.write_text(Path(cw.__file__).read_text())
        def run(*args, input=None):
            return subprocess.run([sys.executable, str(cli), *args], input=input, text=True,
                                  capture_output=True, timeout=10)
        opened = run('create', 'demo', '--approve')
        self.assertEqual(opened.returncode, 0, opened.stderr)
        proposed = run('propose', 'demo', 'app.py', '--stdin', input='print("hi")\n')
        self.assertEqual(proposed.returncode, 0, proposed.stderr)
        review_id = json.loads(proposed.stdout)['review_id']
        denied = run('apply', 'demo', review_id, '--approve', '0'*64)
        self.assertEqual(denied.returncode, 2)
        changed = run('apply', 'demo', review_id, '--approve', review_id)
        self.assertEqual(changed.returncode, 0, changed.stderr)
        read = run('read', 'demo', 'app.py')
        self.assertEqual(json.loads(read.stdout)['content'], 'print("hi")\n')
        self.assertEqual(json.loads(run('list').stdout), ['demo'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
