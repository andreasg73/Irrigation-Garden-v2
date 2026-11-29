"""Dashboard contracts; these checks do not operate real valves or emulate HA layout."""
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]

def walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk(child)

class MobileControls(unittest.TestCase):
    def test_controls_and_hidden_rows_in_both_languages(self):
        for language in ('en', 'pl'):
            with self.subTest(language=language):
                nodes = list(walk(json.loads((ROOT / f'dist/{language}/irrigation_dashboard.json').read_text())))
                stop = [n for n in nodes if n.get('name') == 'STOP' and n.get('icon') == 'mdi:stop-circle-outline']
                self.assertEqual(len(stop), 1)
                self.assertEqual(stop[0]['tap_action'], {'action': 'call-service', 'service': 'script.irrigation_cancel_irrigation'})
                controls = next(n for n in nodes if n.get('cards') and stop[0] in n['cards'])
                self.assertEqual(len(controls['cards']), 2)
                master = controls['cards'][0]
                self.assertEqual(master['entity'], 'input_boolean.irrigation_master_control_switch')
                self.assertEqual(master['tap_action'], {'action': 'toggle'})
                for button in controls['cards']:
                    self.assertIn({'min-height': '52px'}, button['styles']['card'])
                    self.assertNotIn('display', str(button['styles']))
                    self.assertNotIn('0em', str(button['styles']))
                status = next(n for n in nodes if n.get('type') == 'entities' and any(e.get('entity') == 'input_text.irrigation_current_status' for e in n.get('entities', [])))
                rows = status['entities'][1:]
                self.assertEqual(len(rows), 16)
                for zone, row in enumerate(rows, 1):
                    self.assertEqual(row['type'], 'conditional')
                    self.assertEqual(row['conditions'], [{'entity': f'timer.irrigation_zone{zone}_timer', 'state': 'active'}])
                    self.assertEqual(row['row']['entity'], f'timer.irrigation_zone{zone}_timer')
                    self.assertNotIn('card', row)
                self.assertEqual(sum(n.get('type') == 'conditional' and any(c.get('condition') == 'numeric_state' for c in n.get('conditions', [])) for n in nodes), 80)
                title = next(n for n in nodes if 'previous_run_date' in str(n.get('name', '')) and n.get('show_label'))
                self.assertIn({'grid-template-areas': '"n" "l"'}, title['styles']['grid'])
                self.assertIn({'white-space': 'normal'}, title['styles']['label'])

if __name__ == '__main__':
    unittest.main()
