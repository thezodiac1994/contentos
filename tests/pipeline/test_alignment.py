"""The script check against a transcript, and filling in the words an aligner cannot place."""
import pytest

from contentos.media.transcript import misreads
from contentos.media.whisperx_align import timings


@pytest.mark.parametrize("script, heard", [
    ("The first post went up in eighteen seventy four.", "The first post went up in 1874."),
    ("Sixty a week, a hundred and forty at the peak.", "60 a week, 140 at the peak."),
    ("The mail boat crept along the loch from Quillby.", "The mailboat crept along the lock from Quilby."),
    ("They waited at the harbour mouth for the white band.", "They waited at the harbor mouth for the white bend."),
])
def test_recogniser_spelling_is_not_a_misreading(script, heard):
    assert misreads(script, heard) == []


@pytest.mark.parametrize("script, heard", [
    ("The first post went up in eighteen seventy four.", "The first post went up in 1847."),
    ("The boat did not leave before the tide.", "The boat did leave before the tide."),
    ("The crew rang the harbour bell and loaded the sacks.", "The crew loaded the sacks."),
    ("The pilot wrote it in his notebook.", "The pirate wrote it in his newspaper."),
])
def test_wrong_figures_lost_negations_and_missing_words_are(script, heard):
    assert misreads(script, heard)


def test_words_the_aligner_cannot_place_fill_the_gap_between_their_neighbours():
    found = [{"word": "Up", "start": 0.1, "end": 0.3}, {"word": "in", "start": 0.4, "end": 0.5},
             {"word": "1874"}, {"word": "again.", "start": 1.5, "end": 1.9}]
    spans = timings("Up in 1874 again.", found, 2.0)
    assert [(w.word, w.start_s, w.end_s) for w in spans] == [
        ("Up", 0.1, 0.3), ("in", 0.4, 0.5), ("1874", 0.5, 1.5), ("again.", 1.5, 1.9)]
