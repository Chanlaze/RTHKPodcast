import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from trim_time_signal import (
    PREFIX_REFERENCE_SECONDS,
    PREFIX_SEARCH_SECONDS,
    detect_cut,
    detect_prefix_cut,
    find_reference_offset,
    np,
    trim_audio,
)


class SignalTests(unittest.TestCase):
    def detect(self, starts):
        samples = np.zeros(420*8000)
        tone = 10000*np.sin(2*np.pi*1050*np.arange(1600)/8000)
        for start in starts:
            offset = int(start*8000)
            samples[offset:offset+1600] = tone
        responses = [subprocess.CompletedProcess([], 1, b'', b'Duration: 00:30:00.00'),
                     subprocess.CompletedProcess([], 0, samples.astype('<i2').tobytes(), b'')]
        with patch('trim_time_signal.subprocess.run', side_effect=responses):
            return detect_cut('ffmpeg', Path('sample.m4a'))

    def test_six_regular_pulses(self):
        self.assertAlmostEqual(self.detect(range(120, 126)), 1499.94, places=2)

    def test_incomplete_signal_is_preserved(self):
        self.assertIsNone(self.detect(range(120, 125)))

    def test_irregular_pulses_are_preserved(self):
        self.assertIsNone(self.detect([120, 121, 122, 123.5, 124.5, 125.5]))

    def test_ambiguous_sequences_are_preserved(self):
        self.assertIsNone(self.detect(list(range(120, 126))+list(range(140, 146))))

    def test_silence_is_preserved(self):
        self.assertIsNone(self.detect([]))


class PrefixTests(unittest.TestCase):
    def test_finds_reference_offset(self):
        rng = np.random.default_rng(12)
        reference = rng.normal(size=200)
        search = rng.normal(scale=0.05, size=1200)
        search[437:637] += reference

        offset, score = find_reference_offset(search, reference)

        self.assertEqual(offset, 437)
        self.assertGreater(score, 0.99)

    def test_rejects_short_audio(self):
        with self.assertRaisesRegex(ValueError, 'shorter'):
            find_reference_offset(np.zeros(10), np.zeros(20))

    @patch('trim_time_signal.Path.exists', return_value=True)
    @patch('trim_time_signal.decode_audio', side_effect=[np.ones(10), np.ones(20)])
    @patch('trim_time_signal.find_reference_offset', return_value=(142, 0.56))
    def test_accepts_weaker_intro_match_at_recording_start(self, *_):
        self.assertEqual(detect_prefix_cut('ffmpeg', Path('sample.m4a')), 0.0)

    @patch('trim_time_signal.Path.exists', return_value=True)
    @patch('trim_time_signal.decode_audio', side_effect=[np.ones(10), np.ones(20)])
    @patch('trim_time_signal.find_reference_offset', return_value=(4000, 0.56))
    def test_rejects_weaker_intro_match_after_recording_start(self, *_):
        self.assertIsNone(detect_prefix_cut('ffmpeg', Path('sample.m4a')))

    @patch('trim_time_signal.Path.exists', return_value=True)
    @patch('trim_time_signal.decode_audio', side_effect=[np.ones(10), np.ones(20)])
    @patch('trim_time_signal.find_reference_offset', return_value=(4000, 0.86))
    def test_uses_15s_musical_intro_window(self, _, mock_decode, __):
        self.assertEqual(detect_prefix_cut('ffmpeg', Path('sample.m4a')), 2.0)
        self.assertEqual(
            mock_decode.call_args_list[0].kwargs.get('duration'),
            PREFIX_REFERENCE_SECONDS,
        )
        self.assertEqual(
            mock_decode.call_args_list[1].kwargs.get('duration'),
            PREFIX_SEARCH_SECONDS,
        )


class TrimAudioTests(unittest.TestCase):
    def test_keeps_start_when_intro_not_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_cwd = Path.cwd()
            os.chdir(tmp)
            try:
                audio_path = Path('sample.m4a')
                audio_path.write_bytes(b'original-audio-bytes')

                def fake_ffmpeg(cmd, check=True):
                    Path(cmd[-1]).write_bytes(b'trimmed-audio-bytes')
                    return subprocess.CompletedProcess(cmd, 0)

                with (
                    patch('trim_time_signal.detect_prefix_cut', return_value=None),
                    patch('trim_time_signal.detect_tail_cut', return_value=1500.0),
                    patch('trim_time_signal.subprocess.run', side_effect=fake_ffmpeg) as mock_run,
                ):
                    cuts = trim_audio('ffmpeg', audio_path)

                self.assertEqual(cuts, (0.0, 1500.0))
                cmd = mock_run.call_args.args[0]
                self.assertEqual(cmd[cmd.index('-ss') + 1], '0.000')
                self.assertEqual(cmd[cmd.index('-t') + 1], '1500.000')
                self.assertEqual(Path('.tools/audio-originals/sample.m4a').read_bytes(), b'original-audio-bytes')
                self.assertEqual(audio_path.read_bytes(), b'trimmed-audio-bytes')
            finally:
                os.chdir(old_cwd)

    def test_raises_when_tail_not_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_cwd = Path.cwd()
            os.chdir(tmp)
            try:
                audio_path = Path('sample.m4a')
                audio_path.write_bytes(b'original-audio-bytes')
                with (
                    patch('trim_time_signal.detect_prefix_cut', return_value=None),
                    patch('trim_time_signal.detect_tail_cut', return_value=None),
                ):
                    with self.assertRaisesRegex(ValueError, 'Closing time signal'):
                        trim_audio('ffmpeg', audio_path)
            finally:
                os.chdir(old_cwd)


if __name__ == '__main__':
    unittest.main()
