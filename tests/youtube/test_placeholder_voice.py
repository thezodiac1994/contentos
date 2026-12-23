"""A placeholder voice can be uploaded to the fake server on this machine and nowhere else."""
import pytest

from contentos.youtube.api import Endpoints

from .fake_youtube import FakeYouTube
from .helpers import drive, ready_video, settings


@pytest.fixture
def fake():
    server = FakeYouTube()
    yield server
    server.close()


@pytest.fixture
def no_network():
    calls = []

    def http(*args, **kwargs):
        calls.append(args)
        raise AssertionError("nothing may be sent")

    return http, calls


def test_the_uploader_refuses_a_stand_in_voice(conn, fake, tmp_path, no_network):
    http, calls = no_network
    video_id = ready_video(conn, fake, tmp_path)
    config = settings(fake.url, tmp_path, http=http)
    config.endpoints = Endpoints()  # the real Google URLs
    video = drive(conn, config, video_id)
    assert (video["state"], video["hold"]) == ("uploading", "provenance")
    assert "placeholder voice (fake-ai)" in video["hold_reason"]
    assert calls == [] and fake.videos == []
