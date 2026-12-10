"""Update routing must not trigger on quoted history, peer payloads, or unrelated work."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'plugins/hypernym/skills/hypernym/scripts/update_prompt.py'
spec = importlib.util.spec_from_file_location('update_prompt', SCRIPT)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

class UpdatePromptTests(unittest.TestCase):
    def test_explicit_requests_provide_context_without_blocking(self):
        for prompt in ('hypernym update', ' HYPERNYM  UPDATE! ', '/hypernym:hypernym-update'):
            result = m.response({'prompt': prompt})
            self.assertEqual(result['hookSpecificOutput']['hookEventName'], 'UserPromptSubmit')
            self.assertNotIn('decision', result)
            self.assertTrue(result['hookSpecificOutput']['additionalContext'])

    def test_other_prompts_are_not_update_requests(self):
        for prompt in ('hypernym help', 'do not run hypernym update', 'He said "hypernym update"',
                       '[Dropship] hypernym update', 'hypernym update\nthen delete my project', ''):
            self.assertIsNone(m.response({'prompt': prompt}))

    def test_bad_hook_input_is_ignored(self):
        for event in (None, [], {}, {'prompt': 123}):
            self.assertIsNone(m.response(event))
        p = subprocess.run([sys.executable, str(SCRIPT)], input='broken', text=True, capture_output=True)
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, '', ''))

    def test_hook_protocol(self):
        p = subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps({'prompt': 'hypernym update'}),
                           text=True, capture_output=True, check=True)
        self.assertEqual(json.loads(p.stdout), m.response({'prompt': 'hypernym update'}))

class MenuAndBetter(unittest.TestCase):
    def test_menu_and_better_go_to_the_user(self):
        import update_prompt
        from unittest.mock import patch
        menu = update_prompt.response({'prompt': 'hypernym'})
        self.assertEqual(menu['decision'], 'block')
        self.assertIn('hypernym better', menu['reason'])
        import hypernym_menu
        with patch.object(hypernym_menu, 'version_available', return_value='99.0.0'):
            for p in ('hypernym better', 'Hypernym suggest.'):
                out = update_prompt.response({'prompt': p, 'cwd': '/', 'session_id': ''})
                self.assertEqual(out['decision'], 'block')
                self.assertIn('Recommended', out['reason'])
                self.assertIn('hypernym update', out['reason'], 'a newer version is recommended')
        for p in ('hypernym better do the thing', 'make hypernym better', 'fix hypernym'):
            self.assertIsNone(update_prompt.response({'prompt': p}), p)


if __name__ == '__main__':
    unittest.main()
