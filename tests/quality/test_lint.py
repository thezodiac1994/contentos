import pytest

from contentos.quality import lint


@pytest.mark.parametrize("text, surface", [
    ("This is Bullshit", "narration"), ("sh*t happens", "narration"), ("A gory scene", "on_screen"),
    ("The  body   parts", "narration"), ("Deadly Flight", "title"), ("40 KILLED", "thumbnail"),
])
def test_blocked(text, surface):
    assert lint.hits(text, surface)


@pytest.mark.parametrize("text, surface", [
    ("The ship was assessed in Scunthorpe", "title"),
    ("Two crew members died when the dam failed", "narration"),  # plain reporting is allowed in narration
    ("The deadline for the bridge", "title"),
])
def test_allowed(text, surface):
    assert lint.hits(text, surface) == []
