"""Old drafts receive a consistent current projection without rewriting evidence."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from valorant_prep.store import PrepStore
from valorant_prep.speech.identity import POLICY_VERSION
from test_speech_feedback import segment, confirm

ROOT = Path(__file__).resolve().parents[1]


class SpeechPolicyUpgradeTests(unittest.TestCase):
    def setUp(self):
        work = ROOT / 'work/vod-runs'
        work.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix='policy-upgrade-', dir=work)
        self.addCleanup(self.temp.cleanup)
        self.store = PrepStore(Path(self.temp.name) / 'project')
        self.addCleanup(self.store.close)
        self.draft = self.store.create()
        self.draft['segments'] = [segment('s1', cluster_id='mixed', embedding=[1., 0.]),
                                  segment('s2', cluster_id='mixed', embedding=[0., 1.]),
                                  segment('s3', cluster_id='mixed', embedding=[.99, .01])]
        self.draft['annotations'] = [confirm(self.draft['segments'][0]),
                                    confirm(self.draft['segments'][1], 'a2', 'ally-02'),
                                    {'annotation_id': 'text', 'action': 'CORRECT_TEXT',
                                     'segment_id': 's1', 'text_corrected': 'Synthetic correction retained'}]
        self.store._map(self.draft)
        self.frozen = self.store.directory(self.draft['draft_id']) / 'old-frozen-synthetic.json'
        self.frozen.write_bytes(b'{"synthetic":true,"immutable":true}')
        self.draft['submissions'] = [{'handoff_path': str(self.frozen), 'submission_id': 'synthetic-previous'}]
        self.path = self.store.directory(self.draft['draft_id']) / 'draft.json'

    def test_old_or_missing_policy_refreshes_map_and_feedback_without_persisting(self):
        for policy in ({'version': 'speaker-match.v1'}, {}):
            with self.subTest(policy=policy):
                old = copy.deepcopy(self.draft)
                old['speaker_map']['policy'] = policy
                old['speaker_map']['dependency_digest'] = 'old-policy-synthetic-digest'
                old['speaker_map']['assignments'][2].update(identity_state='CONFLICT', participant_id=None,
                    reason='MIXED_CLUSTER_REQUIRES_LOCAL_REVIEW', reference_annotation_ids=[])
                old['last_annotation_impact'] = {'synthetic': 'outdated annotation effect'}
                self.store._save(old)
                original = self.path.read_bytes(), self.path.stat().st_mtime_ns, self.frozen.read_bytes()
                current = self.store.get(old['draft_id'])
                self.assertEqual(current['speaker_map']['policy']['version'], POLICY_VERSION)
                self.assertEqual(current['voice_feedback']['totals']['effective_references'], 2)
                self.assertEqual(current['voice_feedback']['totals']['automatic_candidates'], 1)
                self.assertEqual(current['speaker_map']['assignments'][2]['participant_id'], 'ally-01')
                self.assertEqual(current['segments'][0]['text_corrected'], 'Synthetic correction retained')
                self.assertEqual(current['recommended_segment_ids'], [])
                self.assertNotIn('last_annotation_impact', current)
                for key in ('annotations', 'revision', 'context', 'submissions', 'sources', 'selected_streams'):
                    self.assertEqual(current[key], old[key])
                self.assertEqual(original, (self.path.read_bytes(), self.path.stat().st_mtime_ns, self.frozen.read_bytes()))

    def test_missing_map_rebuilds_and_next_explicit_save_persists_current_policy(self):
        old = copy.deepcopy(self.draft)
        old.pop('speaker_map')
        self.store._save(old)
        current = self.store.get(old['draft_id'])
        self.assertEqual(current['voice_feedback']['totals']['automatic_candidates'], 1)
        updated = self.store.update(current['draft_id'], {'expected_revision': current['revision']})
        self.assertEqual(updated['annotations'], old['annotations'])
        self.assertEqual(updated['revision'], old['revision'] + 1)
        with patch.object(self.store, '_map', side_effect=AssertionError('Current policy need not migrate again')):
            self.assertEqual(self.store.get(old['draft_id'])['speaker_map']['policy']['version'], POLICY_VERSION)
