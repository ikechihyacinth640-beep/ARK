"""Offline, synthetic regression tests; optional model calls mocked with explicit labels."""
from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import video_analysis as va


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires FFmpeg and ffprobe')
class VideoAnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='ark-video-tests-')
        cls.directory = Path(cls.tmp.name)
        cls.video = cls.directory / 'synthetic.mp4'
        argv = ['ffmpeg', '-hide_banner', '-v', 'error', '-nostdin', '-n',
                '-f', 'lavfi', '-i', 'color=c=red:s=320x240:r=20:d=2',
                '-f', 'lavfi', '-i', 'color=c=blue:s=320x240:r=20:d=2',
                '-f', 'lavfi', '-i', 'anullsrc=channel_layout=mono:sample_rate=16000',
                '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[out]', '-map', '[out]', '-map', '2:a',
                '-t', '4', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-threads', '2', str(cls.video)]
        subprocess.run(argv, check=True, capture_output=True, timeout=30)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_actual_timeline_and_media_info(self):
        report = va.analyze_video(self.video, threshold=.1, max_keyframes=4)
        self.assertEqual(report['metadata']['video']['width'], 320)
        self.assertEqual(report['metadata']['video']['height'], 240)
        self.assertAlmostEqual(report['metadata']['duration_seconds'], 4.0, places=2)
        self.assertEqual(report['metadata']['audio']['channels'], 1)
        self.assertFalse(report['partial'])
        self.assertEqual(len(report['scenes']), 2)
        self.assertAlmostEqual(report['scenes'][1]['start_seconds'], 2.0, delta=.5)
        self.assertLessEqual(len(report['keyframes']), 4)
        self.assertEqual(report['vision']['status'], 'not_requested')
        self.assertEqual(report['speech']['status'], 'not_requested')
        self.assertTrue(all('visual_labels' not in frame for frame in report['keyframes']))

    def test_actual_cli_keyframe_export(self):
        out = self.directory / 'private-frames'
        result = subprocess.run([sys.executable, str(Path(va.__file__)), str(self.video),
                                 '--scan-seconds', '1.5', '--max-keyframes', '2', '--frame-dir', str(out)],
                                check=True, capture_output=True, text=True, timeout=90)
        report = json.loads(result.stdout)
        self.assertTrue(report['partial'])
        self.assertEqual(report['analyzed_seconds'], 1.5)
        self.assertEqual(len(report['keyframes']), 2)
        for frame in report['keyframes']:
            f = out / frame['file']
            self.assertTrue(f.is_file())
            self.assertTrue(f.read_bytes().startswith(b'\xff\xd8'))
        with self.assertRaisesRegex(va.AnalysisError, 'must not already exist'):
            va.analyze_video(self.video, frame_dir=out, max_keyframes=0)

    def test_resource_and_file_validation(self):
        for bad in (0, float('nan'), 10000):
            with self.assertRaises(va.AnalysisError):
                va.analyze_video(self.video, scan_seconds=bad)
        with self.assertRaises(va.AnalysisError):
            va.analyze_video(self.video, max_keyframes=99)
        with self.assertRaises(va.AnalysisError):
            va.analyze_video(self.video, threshold=0)
        with self.assertRaises(va.AnalysisError):
            va.analyze_video('https://example.org/video.mp4')
        with self.assertRaises(va.AnalysisError):
            va.analyze_video(self.directory / 'nonexistent.mp4')
        link = self.directory / 'symlink.mp4'
        link.symlink_to(self.video)
        with self.assertRaisesRegex(va.AnalysisError, 'Symbolic-link'):
            va.analyze_video(link)
        bad = self.directory / 'malformed.mp4'
        bad.write_text('not a media file')
        with self.assertRaises(va.AnalysisError):
            va.analyze_video(bad)

    def test_optional_model_orchestration_mocked(self):
        model = self.directory / 'mock-local-model'
        model.mkdir()
        (model / 'config.json').write_text('{}')
        labels = [[{'label': 'test classification', 'confidence': 0.9}]]
        transcript = {'status': 'completed', 'engine': 'mock', 'segments': []}
        with patch.object(va, 'visual_labels', return_value=labels) as vision, \
             patch.object(va, 'transcribe', return_value=transcript) as speech:
            report = va.analyze_video(self.video, scan_seconds=1, max_keyframes=1,
                                      vision_model=model, speech_model=model, language='en')
        vision.assert_called_once()
        speech.assert_called_once()
        self.assertEqual(report['keyframes'][0]['visual_labels'], labels[0])
        self.assertEqual(report['speech']['status'], 'completed')
        self.assertEqual(report['vision']['status'], 'completed')

    def test_actual_cli_rejects_unknown_input(self):
        proc = subprocess.run([sys.executable, str(Path(va.__file__)), 'https://example.test/private.mp4'],
                              capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 2)
        self.assertIn('existing local video file', proc.stderr)


if __name__ == '__main__':
    unittest.main(verbosity=2)
