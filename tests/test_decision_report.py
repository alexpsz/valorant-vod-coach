"""Synthetic mapping/export checks; these do not assess real coaching quality."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import unittest

import test_analysis_runtime as fixtures
from test_decision_runtime import case_fixture
from valorant_analysis.contracts import AnalysisError, canonical_sha256, read_json, sha256
from valorant_analysis.decision_contracts import validate_case
from valorant_analysis.decision_report import render_case_report, write_case_report
from valorant_analysis.decision_runtime import submit_case


class DecisionReportTests(unittest.TestCase):
    setUp = fixtures.AnalysisRuntimeTests.setUp
    tearDown = fixtures.AnalysisRuntimeTests.tearDown
    evidence = fixtures.AnalysisRuntimeTests.evidence
    stamp = fixtures.AnalysisRuntimeTests.stamp
    packet = fixtures.AnalysisRuntimeTests.packet

    def record(self, case=None):
        self.packet()
        return submit_case(self.run, case or case_fixture(), self.root)

    def assert_hold(self, code, operation):
        with self.assertRaises(AnalysisError) as caught:
            operation()
        self.assertEqual(caught.exception.code, code)

    def test_stable_render_preserves_mapping_and_does_not_claim_viewing(self):
        record = self.record()
        rendered = render_case_report(record)
        self.assertEqual(rendered, render_case_report(copy.deepcopy(record)))
        self.assertNotIn('\r', rendered)
        self.assertIn('00:01.500', rendered)
        self.assertIn('00:01.000', rendered)
        self.assertIn('packet\\-pov / e\\-pov', rendered)
        self.assertIn('不能替代完整整场报告', rendered)
        self.assertIn('不表示渲染器已打开', rendered)
        self.assertIn('NOT_ASSESSED', rendered)
        self.assertNotIn(str(self.root), rendered)
        self.assertNotIn(str(self.sources[0]['path']), rendered)

    def test_unmapped_private_fields_and_blocked_accusation_are_never_exported(self):
        case = case_fixture()
        case['private_notes'] = {'source_path': str(self.sources[0]['path']), 'transcript': 'PRIVATE_RAW_TRANSCRIPT'}
        case['premises'] = [{'premise_id': 'route', 'name': 'route_safe', 'status': 'UNKNOWN',
                             'source_id': 'pov', 'valid_window_ms': [500, 2000], 'observation_ids': []}]
        blocked = copy.deepcopy(case['judgments'][0])
        blocked.update(judgment_id='blocked', kind='MISSED_SUPPORT', status='INFERRED', strength='STRONG',
                       statement='PRIVATE_UNSUPPORTED_ACCUSATION', alternative='PRIVATE_ALTERNATIVE',
                       premise_ids=['route'])
        case['judgments'].append(blocked)
        rendered = render_case_report(self.record(case))
        self.assertNotIn('PRIVATE_', rendered)
        self.assertIn('路线风险', rendered)
        self.assertIn('暂不发布', rendered)
        self.assertIn('不阻断无关发现', rendered)

    def test_conditional_qualifier_stays_next_to_judgment(self):
        case = case_fixture()
        case['premises'] = [{'premise_id': 'release', 'name': 'original_task_releasable', 'status': 'UNKNOWN',
                             'source_id': 'pov', 'valid_window_ms': [500, 2000], 'observation_ids': []}]
        case['options'] = [{'option_id': 'handoff', 'action': '合成交接候选', 'conditions': '若原任务可交接',
                            'premise_ids': ['release'], 'feasibility': 'CONDITIONAL'}]
        j = case['judgments'][0]
        j.update(kind='TACTICAL_COMPARISON', status='INFERRED', strength='CONDITIONAL',
                 statement='若原任务可交接，可比较合流；本例未确认交接。',
                 conditions='若原任务可交接', alternative='原任务可能仍需继续', option_ids=['handoff'],
                 conditional_premise_ids=['release'])
        case['report_mapping'][0]['text'] = j['statement']
        rendered = render_case_report(self.record(case))
        decision_section = rendered.split('## 决策比较')[1].split('## 执行过程')[0]
        self.assertIn(j['statement'], decision_section)
        self.assertIn('影响本判断的未决前提', decision_section)
        self.assertIn('不认定条件已成立', decision_section)

    def test_changed_text_hash_or_self_acceptance_cannot_render(self):
        record = self.record()
        altered = copy.deepcopy(record)
        altered['case']['report_mapping'][0]['text'] += ' New blame.'
        self.assert_hold('HOLD_DECISION_CHANGED', lambda: render_case_report(altered))
        altered['input_fingerprint'] = canonical_sha256(altered['case'])
        self.assert_hold('HOLD_REPORT_MAPPING', lambda: render_case_report(altered))
        altered = copy.deepcopy(record)
        altered['validation']['coaching_acceptance'] = 'ACCEPTED'
        self.assert_hold('HOLD_CONTENT_REVIEW_REQUIRED', lambda: render_case_report(altered))

    def test_displayed_local_paths_rejected_html_is_inert(self):
        case = case_fixture()
        statement = '<img src="https://invalid.example/tracker" onerror="alert(1)">'
        case['judgments'][0]['statement'] = statement
        case['report_mapping'][0]['text'] = statement
        record = self.record(case)
        rendered = render_case_report(record)
        self.assertNotIn('<img', rendered)
        self.assertIn('&lt;img', rendered)
        for path in ('C:\\Users\\private\\secret.txt', '/home/private/secret.txt', '\\\\host\\share\\secret',
                     'file:///tmp/secret', '/secret.txt', '路径：/home/private/secret.txt'):
            altered = copy.deepcopy(record)
            altered['case']['judgments'][0]['statement'] = path
            altered['case']['report_mapping'][0]['text'] = path
            altered['input_fingerprint'] = canonical_sha256(altered['case'])
            self.assert_hold('HOLD_REPORT_PRIVACY', lambda: render_case_report(altered))

    def test_inferred_observation_and_identity_stay_uncertain_in_information_table(self):
        case = case_fixture()
        case['identities'][0]['status'] = 'INFERRED'
        case['observations'][0]['status'] = 'INFERRED'
        case['judgments'][0].update(status='INFERRED', alternative='主体可能不同，不能确认该身份')
        rendered = render_case_report(self.record(case))
        information = rendered.split('## 玩家当时的信息边界')[1].split('## 决策比较')[0]
        self.assertIn('线索内容是推断', information)
        self.assertIn('主体身份仍为推定或未知', information)
        self.assertIn('身份状态', rendered)

    def test_local_observation_respects_outcome_dimension(self):
        case = case_fixture()
        case['judgments'][0].update(dimension='OUTCOME', statement='合成结果只属于结果维度')
        case['report_mapping'][0]['text'] = case['judgments'][0]['statement']
        rendered = render_case_report(self.record(case))
        situation = rendered.split('## 局面')[1].split('## 玩家当时的信息边界')[0]
        outcome = rendered.split('## 结果')[1].split('## 训练行动')[0]
        self.assertNotIn('合成结果只属于结果维度', situation)
        self.assertIn('合成结果只属于结果维度', outcome)

    def test_future_cue_not_laundered_into_published_information(self):
        record = self.record()
        altered = copy.deepcopy(record)
        altered['case']['information'][0]['available_ms'] = [1600, 1600]
        altered['input_fingerprint'] = canonical_sha256(altered['case'])
        self.assert_hold('HOLD_INFORMATION_LEAK', lambda: render_case_report(altered))

    def test_new_report_revisions_bind_case_and_never_overwrite(self):
        record = self.record()
        case_before = Path(record['receipt']['path']).read_bytes()
        first = write_case_report(self.run, 'case-1', self.root)
        first_bytes = Path(first['path']).read_bytes()
        second = write_case_report(self.run, 'case-1', self.root)
        self.assertEqual(first['report_revision'], 1)
        self.assertEqual(second['report_revision'], 2)
        self.assertNotEqual(first['path'], second['path'])
        self.assertEqual(Path(first['path']).read_bytes(), first_bytes)
        self.assertEqual(first['sha256'], second['sha256'])
        self.assertEqual(first['case_sha256'], sha256(record['receipt']['path']))
        self.assertEqual(first['input_fingerprint'], canonical_sha256(record['case']))
        self.assertEqual(Path(record['receipt']['path']).read_bytes(), case_before)
        manifest = read_json(first['manifest_path'])
        self.assertEqual(manifest['scope'], 'PARTIAL_CASE_ONLY')
        contract = Path(__file__).resolve().parents[1] / 'docs/design/decision-case-contract.md'
        self.assertEqual(manifest['report_contract_sha256'], sha256(contract))
        self.assertIs(manifest['external_publication'], False)
        self.assertNotIn(str(self.root), json.dumps(manifest))
        self.assertFalse((self.run.parent / '.analysis-writer.lock').exists())

    def test_tampered_case_receipt_blocks_export_without_new_report(self):
        record = self.record()
        receipt = Path(record['receipt']['path'])
        original = receipt.read_bytes()
        receipt.write_bytes(original + b' ')
        try:
            self.assert_hold('HOLD_DECISION_CHANGED', lambda: write_case_report(self.run, 'case-1', self.root))
            self.assertFalse((self.run.parent / 'decision-runtime/reports').exists())
        finally:
            receipt.write_bytes(original)

    def test_new_case_revision_retains_previous_report_and_binds_new_hash(self):
        record = self.record()
        old = write_case_report(self.run, 'case-1', self.root)
        old_bytes = Path(old['path']).read_bytes()
        case = case_fixture()
        case.update(revision=2, previous_revision_sha256=record['receipt']['sha256'], revision_reason='Synthetic changed scope')
        case['judgments'][0]['scope'] = 'Changed synthetic scope only.'
        updated = submit_case(self.run, case, self.root)
        new = write_case_report(self.run, 'case-1', self.root)
        self.assertEqual(new['case_sha256'], updated['receipt']['sha256'])
        self.assertNotEqual(old['case_sha256'], new['case_sha256'])
        self.assertEqual(Path(old['path']).read_bytes(), old_bytes)

    def test_public_synthetic_fixture_has_reproducible_render_without_media(self):
        base = Path(__file__).resolve().parents[1] / 'examples/decision-cases'
        case = read_json(base / 'case.synthetic.json')
        context = read_json(base / 'context.synthetic.json')
        checked = validate_case(case, context['state'], context['packets'], context['participants'])
        record = {'schema_version': 'valorant-decision-revision.v1', 'case': case,
                  'validation': checked, 'input_fingerprint': canonical_sha256(case), 'external_publication': False}
        rendered = render_case_report(record)
        self.assertIn('纯合成机械示例', rendered)
        self.assertEqual(checked['report_statement_count'], 5)
        self.assertEqual(checked['judgments']['synthetic-blocked-blame']['status'], 'BLOCKED')
        # This fixed-output checksum detects layout/mapping drift only. It is not
        # a real report, visual-evidence receipt or coaching-quality gold label.
        self.assertEqual(hashlib.sha256(rendered.encode('utf-8')).hexdigest(),
                         'd2769d515743e0220a219e824bba57d95f1ad60bfd610f9842d4ce617cd1d6e8')


if __name__ == '__main__':
    unittest.main()
