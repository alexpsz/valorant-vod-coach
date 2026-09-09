import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import uuid

from valorant_prep.speech.checkpoints import Checkpoints, decode_key, asr_key
from valorant_prep.speech import prepare_audio
from valorant_prep.speech.media import fingerprint

ROOT = Path(__file__).resolve().parents[1]


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.work = ROOT/'work/vod-runs'/('checkpoint-test-'+uuid.uuid4().hex)
        self.work.mkdir(parents=True)
        self.cache = Checkpoints(self.work/'stage-cache', ROOT/'work/vod-runs')

    def test_corruption_missing_artifact_and_key_mismatch_fail_closed(self):
        artifact = self.work/'audio.wav'
        artifact.write_bytes(b'original derivative')
        self.cache.save('decode','key',{'ok':True},[artifact])
        self.assertEqual(self.cache.load('decode','key'),{'ok':True})
        self.assertIsNone(self.cache.load('decode','different'))
        artifact.write_bytes(b'changed derivative')
        self.assertIsNone(self.cache.load('decode','key'))
        self.cache.save('asr','key',{'rows':[]})
        path = self.work/'stage-cache/asr-key.json'
        value = json.loads(path.read_text())
        value['payload']['rows']=['tampered']
        path.write_text(json.dumps(value))
        self.assertIsNone(self.cache.load('asr','key'))

    def test_dependencies_invalidate_only_relevant_stage(self):
        source = {'path':'source','fingerprint':{'size_bytes':12,'mtime_ns':34}}
        cap = {'ffmpeg':{'version':'a'},'ffprobe':{'version':'b'}}
        key = decode_key(source,1,cap)
        changed=copy.deepcopy(source);changed['fingerprint']['mtime_ns']+=1
        self.assertNotEqual(key,decode_key(changed,1,cap))
        self.assertNotEqual(key,decode_key(source,2,cap))
        a=asr_key(key,{'version':'a'},{'device':'cpu'})
        self.assertNotEqual(a,asr_key(key,{'version':'b'},{'device':'cpu'}))
        self.assertNotEqual(a,asr_key(key,{'version':'a'},{'device':'cuda'}))
        self.assertEqual(a,asr_key(key,{'version':'a'},{'device':'cpu','diarization_device':'cuda'}))

    def test_diarization_crash_resumes_without_decode_or_asr(self):
        source_path=self.work/'synthetic.wav';source_path.write_bytes(b'fixture')
        audio=self.work/'derived.wav';audio.write_bytes(b'derivative fixture')
        source={'source_id':'s','path':str(source_path),'fingerprint':fingerprint(source_path),'synthetic_fixture':True}
        decoded={'clock':{'sample_count':16000,'sample_rate':16000,'model_sample_count':16000,'spans':[]},
                 'model_audio_path':str(audio),'original_channels_path':str(audio),'artifacts':[{'path':str(audio)}]}
        cap={'ffmpeg':{'status':'AVAILABLE','version':'test'},'ffprobe':{'status':'AVAILABLE','version':'test'},
             'stages':{'asr':{'gaps':[]},'diarization':{'gaps':[]}}}
        cap['ffmpeg']['path']=cap['ffprobe']['path']='test'
        config={'project_root':str(ROOT),'allow_synthetic_sources':True,'asr_model_path':'fixture'}
        events=[]
        with patch('valorant_prep.speech.capabilities',return_value=cap), \
             patch('valorant_prep.speech.decode_audio',return_value=decoded) as decode, \
             patch('valorant_prep.speech.adapters.model_identity',return_value={'model':'fixture'}), \
             patch('valorant_prep.speech.checkpoints.asr_key',return_value='fixture'), \
             patch('valorant_prep.speech.adapters.transcribe',return_value=([],{'model':'fixture'})) as transcribe, \
             patch('valorant_prep.speech.adapters.offline_environment'), \
             patch('valorant_prep.speech.combine_segments',return_value=[]), \
             patch('valorant_prep.speech.adapters.diarize',side_effect=[SystemExit('worker crashed'),([],[],{},None)]):
            with self.assertRaises(SystemExit):
                prepare_audio([source],[{'source_id':'s','stream_index':1}],self.work/'attempt-1',config)
            result=prepare_audio([source],[{'source_id':'s','stream_index':1}],self.work/'attempt-2',config,events.append)
        self.assertEqual(decode.call_count,1)
        self.assertEqual(transcribe.call_count,1)
        self.assertTrue(result['audio_manifest']['sources'][0]['asr_reused'])
        self.assertIn('asr_reused',[e['stage'] for e in events])
