import shutil
import subprocess

import numpy as np
import pytest

from contentos.quality import originality, text, thumbnail, visual, voice

from . import fixtures

needs = lambda tool: pytest.mark.skipif(shutil.which(tool) is None, reason=f"{tool} is not installed")

HUMAN = ("The Zibbleton bridge opened in 1871. Nobody trusted it. Mayor Orla Penn walked a herd of 40 goats across "
         "before she let a single cart on, and the council minutes record that two of them refused.")
SLOP = ("Let's dive in to the rich tapestry of history. Let's dive in to a hidden gem of the past. "
        "Experts say this place was truly amazing in many ways. Many people believe it changed everything forever.")


def test_ai_spam_tells_rank_slop_above_plain_human_writing():
    slop, human = text.tells(SLOP), text.tells(HUMAN)
    assert slop["score"] > human["score"] + 1
    assert "let's dive in" in slop["stock_phrases"] and slop["repeated_openings"] >= 1 and slop["vague_claims"]
    assert text.percentile([1, 2, 3, 4, 5], 0.9) == pytest.approx(4.6)


def test_originality_threshold_with_a_fake_embedder():
    vocabulary = {}

    def embed(texts):
        out = np.zeros((len(texts), 64))
        for i, t in enumerate(texts):
            for w in t.lower().split():
                out[i, vocabulary.setdefault(w, len(vocabulary))] += 1
        return out

    assert originality.max_cosine("a b c d", ["a b c d"], embed) == pytest.approx(1)
    assert originality.max_cosine("a b c d", ["e f g h"], embed) == 0
    assert originality.max_cosine("a b c d", [], embed) == 0


@pytest.mark.skipif(not __import__("os").environ.get("CONTENTOS_LOCAL_MODELS"), reason="set CONTENTOS_LOCAL_MODELS=1")
def test_originality_with_minilm():
    same = originality.max_cosine(HUMAN, ["In 1871 the bridge at Zibbleton opened, and few people trusted it."])
    other = originality.max_cosine(HUMAN, ["A recipe for lentil soup with cumin and lemon."])
    assert same > 0.6 > 0.3 > other
    assert originality.max_cosine(HUMAN, [HUMAN]) > originality.MAX_COSINE


def test_word_error_rate():
    assert voice.word_error_rate("the cat sat on the mat", "The cat sat on the mat.") == 0
    assert voice.word_error_rate("the cat sat", "the bat sat down") == pytest.approx(2 / 3)


def test_voice_features_separate_a_flat_tone_from_a_varied_one():
    t = np.arange(voice.SR * 6) / voice.SR
    flat = 0.5 * np.sin(2 * np.pi * 120 * t)
    bursts = (np.sin(2 * np.pi * 0.7 * t) > -0.3).astype(float)
    varied = 0.5 * np.sin(2 * np.pi * np.cumsum(140 + 60 * np.sin(2 * np.pi * 0.5 * t)) / voice.SR) * bursts
    a, b = voice.features(flat.astype(np.float32)), voice.features(varied.astype(np.float32))
    assert a["pitch_range_st"] < 0.5 < 4 < b["pitch_range_st"]
    ranges = voice.human_range([b, b, b])
    assert ranges["pitch_range_st"] == (b["pitch_range_st"], b["pitch_range_st"])
    assert voice.human_range([b]) is None


@needs("espeak-ng")
@pytest.mark.skipif(not __import__("os").environ.get("CONTENTOS_LOCAL_MODELS"), reason="set CONTENTOS_LOCAL_MODELS=1")
def test_transcription_of_synthetic_speech(tmp_path):
    line = "The old bridge was opened in the spring, and the whole town came to watch."
    clip = fixtures.speech(tmp_path / "synthetic.wav", line)
    assert voice.word_error_rate(line, voice.transcribe(clip)) < 0.35


def test_visual_checks():
    episode = ["ColdOpen", "Timeline", "MapJourney", "KeyTerm", "Outro"]
    assert visual.check(episode, [episode], 0, 10, 4)["problems"] == ["100% of the scene sequence repeats a recent episode"]
    ok = visual.check(episode, [["Outro", "AnimatedChart", "ColdOpen"]], 1, 10, 6.0)
    assert ok["passed"]
    assert not visual.check(episode, [], 2, 10, 6.5)["passed"]


@needs("ffmpeg")
def test_longest_static_shot(tmp_path):
    out = tmp_path / "synthetic.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=3:s=320x180:r=10", "-f", "lavfi", "-i",
                    "color=c=blue:d=8:s=320x180:r=10", "-filter_complex", "[0][1]concat=n=2", str(out)], check=True)
    assert visual.longest_static_s(out) == pytest.approx(8, abs=0.5)


@needs("tesseract")
def test_thumbnail_legibility_contrast_and_similarity(tmp_path):
    clear = fixtures.thumbnail(tmp_path / "clear.png", "GOAT BRIDGE")
    faint = fixtures.thumbnail(tmp_path / "faint.png", "GOAT BRIDGE", fg="#3a4048")
    tiny = fixtures.thumbnail(tmp_path / "tiny.png", "GOAT BRIDGE", size=28)
    good = thumbnail.measure(clear, "GOAT BRIDGE")
    assert good["legibility"] >= 80 and good["contrast"] >= 4.5
    assert thumbnail.measure(faint, "GOAT BRIDGE")["contrast"] < 4.5
    assert thumbnail.measure(tiny, "GOAT BRIDGE")["legibility"] < 80
    assert thumbnail.similarity(clear, clear) == pytest.approx(1)
    assert thumbnail.similarity(clear, fixtures.thumbnail(tmp_path / "other.png", "A B C", bg="#aa3300")) < 0.85
