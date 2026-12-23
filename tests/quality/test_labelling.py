import pytest
from fastapi.testclient import TestClient

from contentos import db
from contentos.quality import gold
from contentos.quality.__main__ import main
from contentos_api.app import app

from . import fixtures


@pytest.fixture
def setup(db_url, tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("CONTENTOS_GOLD_DIR", str(tmp_path))
    monkeypatch.delenv("LABEL_TOKEN", raising=False)
    fixtures.example(tmp_path, "grip", "a.txt", "SYNTHETIC <script>alert(1)</script>", synthetic=True)
    return tmp_path


def local():
    return TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 5000))


def test_label_then_correct(setup, db_url):
    client = local()
    page = client.get("/label/grip").text
    assert "&lt;script&gt;" in page and "<script>" not in page and "Synthetic test fixture" in page
    sha = gold.examples("grip")[0].sha256()
    form = {"key": "examples/grip/a.txt", "sha": sha, "verdict": "bad", "reason": "slow"}
    assert "All done" in client.post("/label/grip", data=form).text
    assert "1 of 1 labelled" in client.get("/label").text
    assert "You marked this bad" in client.get("/label/grip?key=examples/grip/a.txt").text
    client.post("/label/grip", data={**form, "verdict": "good"})
    with db.connect(db_url) as conn:
        [row] = gold.labels(conn, "grip").values()
    assert row["is_good"] and row["is_synthetic"]


def test_refusals(setup):
    client = local()
    form = {"key": "examples/grip/a.txt", "sha": "0" * 64, "verdict": "good"}
    assert client.post("/label/grip", data=form).status_code == 409
    assert client.post("/label/grip", data=form, headers={"origin": "http://evil.test"}).status_code == 403
    assert client.get("/example/grip/..%2F..%2Fetc%2Fpasswd").status_code == 404
    assert client.get("/label/nope").status_code == 404
    assert TestClient(app, client=("192.168.1.9", 5000)).get("/label").status_code == 403
    assert TestClient(app, base_url="http://evil.test", client=("127.0.0.1", 5000)).get("/label").status_code == 403


def test_token_opens_the_page_to_a_phone(setup, monkeypatch):
    monkeypatch.setenv("LABEL_TOKEN", "synthetic-token-for-tests")
    phone = TestClient(app, base_url="http://192.168.1.2:8000", client=("192.168.1.9", 5000))
    assert phone.get("/label").status_code == 403
    assert phone.get("/label?token=wrong").status_code == 403
    assert phone.get("/label?token=synthetic-token-for-tests").status_code == 200
    assert phone.get("/label").status_code == 200


def test_import_and_calibrate_from_the_command_line(setup, capsys, tmp_path):
    source = tmp_path / "opening.txt"
    source.write_text("SYNTHETIC opening")
    assert main(["import", "naturalness", str(source), "--synthetic"]) == 0
    [example] = gold.examples("naturalness")
    assert example.synthetic
    assert main(["calibrate", "--require-pass"]) == 1
    assert "FAIL: advisory" in capsys.readouterr().out
    assert (setup / "reports" / "calibration.md").exists()
