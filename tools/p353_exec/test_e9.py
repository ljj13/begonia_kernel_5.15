"""Offline source contracts + deterministic burst model; no kernel build."""
import re
import unittest
from pathlib import Path


SOC = Path(__file__).resolve().parents[2] / 'kernel/src/drivers/soc/mediatek'
HEADER = (SOC / 'begonia_e9.h').read_text(encoding='utf-8')
DRIVER = (SOC / 'begonia_android_obs.c').read_text(encoding='utf-8')
ROWS = re.findall(r'\{ "(/[^"\n]+)", "(\w+)" \}', HEADER)


class E9Test(unittest.TestCase):
    def test_fixed_labels(self):
        self.assertEqual(len(ROWS), 15)
        self.assertEqual(len(dict(ROWS)), len(ROWS))
        self.assertEqual(len(set(dict(ROWS).values())), len(ROWS))
        self.assertIn('!strcmp(path, e9_names[i].path)', HEADER)
        self.assertIn('return -1;', HEADER)

    def test_atomic_first_event_gate(self):
        body = DRIVER.split('int id = e9_index(bprm->filename);',1)[1].split('stage = aobs_classify_exec',1)[0]
        self.assertIn('task_tgid_nr(p) == 1 || ppid == 1', body)
        ordered = ['spin_lock_irqsave(&aobs_lock, irq)', 'first = e9_launch_update(&e9_launches[id], ns)',
                   'spin_unlock_irqrestore(&aobs_lock, irq)', 'first || __ratelimit(&e9_repeats)',
                   'pr_notice("E9 exec=']
        positions = [body.index(v) for v in ordered]
        self.assertEqual(positions, sorted(positions))
        self.assertIn('DEFINE_RATELIMIT_STATE(e9_repeats, DEFAULT_RATELIMIT_INTERVAL, DEFAULT_RATELIMIT_BURST)',
                      ' '.join(DRIVER.split()))

    def test_one_window_flood(self):
        # A single printk callsite previously discarded every later service.
        labels = dict(ROWS)
        stream = ['/init'] * 50 + list(labels) * 3 + ['/init.test', '/init/']
        legacy = [labels[path] for path in stream if path in labels][:10]
        self.assertEqual(set(legacy), {'root_init'})
        seen, emitted, budget = set(), [], 10
        for path in stream:
            if path not in labels:
                continue
            if path in seen:
                if not budget:
                    continue
                budget -= 1
            seen.add(path)
            emitted.append(labels[path])
        self.assertEqual(set(emitted), set(labels.values()))
        self.assertEqual(len(emitted), len(labels) + 10)

    def test_shutdown_redaction(self):
        self.assertIn('action == SYS_RESTART ? e9_reason(data) : "unavailable"', DRIVER)
        reason = HEADER.split('e9_reason(const char *s)', 1)[1]
        self.assertEqual(re.findall(r'return (.*?);', reason),
                         ['"unspecified"', '"recovery"', '"bootloader"', '"userspace"', '"other"'])


if __name__ == '__main__':
    unittest.main()
