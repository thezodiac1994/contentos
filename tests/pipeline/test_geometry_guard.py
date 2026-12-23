"""Places come from the gazetteer and figures from a cited source or a calculation. Synthetic data."""
import pytest

from contentos.numbers import numbers
from contentos.pipeline import diagrams, manifest
from contentos.pipeline.gazetteer import UnknownPlace, natural_earth, record

from .test_handlers import QUILL, Model, critiques, run, scenes, seed, video

FROM, TO = "Inverness, United Kingdom", "Fort William, United Kingdom"
URL = "https://example.invalid/a"
SOURCES = {URL: {"url": URL, "title": "Synthetic", "excerpt": "In 1874 they carried sixty letters, later 140."}}


def route(*stops, **extra):
    return {"places": [{"name": n} for n in stops], "routes": [{"via": list(stops)}],
            "camera": [{"t": 0, "focus": list(stops)}], **extra}


def figures(composition, props, calculations=(), citations=(URL,)):
    return diagrams.figure_faults(composition, props, list(citations), list(calculations), SOURCES, natural_earth())


def test_the_gazetteer_is_a_licensed_file_and_needs_the_country():
    assert (record()["status"], record()["source_type"]) == ("verified", "cc0_verified")
    assert natural_earth().find(FROM).at == [-4.2333, 57.4671]
    for query, why in (("Inverness", "needs its country"), ("Springfield, United States of America", "could be any"),
                       ("Quillby, United Kingdom", "not in the gazetteer")):
        with pytest.raises(UnknownPlace, match=why):
            natural_earth().find(query)
    assert natural_earth().find("Springfield, Illinois").region == "Illinois"


def test_a_model_names_places_and_the_gazetteer_places_them():
    drawn, faults = diagrams.resolve("RouteTrace", route(FROM, TO), natural_earth())
    assert not faults and not manifest.props_errors("RouteTrace", drawn)
    assert [p["name"] for p in drawn["places"]] == ["Inverness", "Fort William"]
    assert drawn["routes"][0]["points"][0] == natural_earth().find(FROM).at
    assert not diagrams.map_faults("RouteTrace", drawn, natural_earth())
    # Coordinates are not something a model is allowed to write.
    assert diagrams.draft_errors("RouteTrace", drawn)

    drawn["places"][0]["at"] = [-4.0, 57.0]
    drawn["routes"][0]["points"].insert(1, [-5.0, 57.0])
    assert len(diagrams.map_faults("RouteTrace", drawn, natural_earth())) == 2


@pytest.mark.parametrize("composition, props, untraced", [
    ("AnimatedChart", {"title": "Letters in 1874", "bars": [{"label": "a", "value": 60}]}, []),
    ("AnimatedChart", {"title": "Letters", "bars": [{"label": "a", "value": 61}]}, ["61"]),
    ("Timeline", {"title": "Dates", "events": [{"when": "1875", "label": "x"}]}, ["1875"]),
    ("KineticType", {"lines": ["ninety boats"]}, ["90"]),
    ("ComparisonTable", {"columns": ["a", "b"], "rows": [{"label": "l", "values": ["140", "150"]}]}, ["150"]),
    ("ChapterCard", {"number": 7, "title": "The boats"}, []),
])
def test_figures_on_screen_must_be_in_a_cited_source(composition, props, untraced):
    assert [f.split()[2] for f in figures(composition, props)] == untraced


def test_a_source_the_scene_does_not_cite_traces_nothing():
    assert figures("NumberCounter", {"value": 140, "unit": "letters", "label": "peak"}, citations=())


def test_declared_calculations_are_redone():
    def counter(value):
        return {"value": value, "unit": "x", "label": "x"}

    letters = [{"value": 60, "source": URL}, {"value": 140, "source": URL}]
    assert not figures("NumberCounter", counter(200), [{"op": "sum", "inputs": letters, "result": 200}])
    assert not figures("NumberCounter", counter(2.3), [{"op": "ratio", "inputs": letters[::-1], "result": 2.3}])
    wrong = figures("NumberCounter", counter(210), [{"op": "sum", "inputs": letters, "result": 210}])
    assert "it comes to 200.00" in wrong[0] and "210" in wrong[1]
    unsourced = [{"value": 61, "source": URL}, letters[0]]
    assert "not in cited source" in figures("NumberCounter", counter(121),
                                            [{"op": "sum", "inputs": unsourced, "result": 121}])[0]
    places = [{"place": FROM}, {"place": TO}]
    assert not figures("NumberCounter", counter(56), [{"op": "distance_miles", "inputs": places, "result": 56}])
    assert figures("NumberCounter", counter(42), [{"op": "distance_miles", "inputs": places, "result": 42}])


def test_numbers_read_the_same_in_words_and_digits():
    assert numbers("eighteen seventy four, a hundred and forty, nineteen oh nine, 1,874") == [1874, 140, 1909, 1874]
    assert numbers("one of the boats") == []


def script(*bad_attempts, bad):
    """A writer that gets the map wrong `bad_attempts` times."""
    calls = []

    def answer(data):
        calls.append(data)
        out = scenes("vellum", [s["url"] for s in data["sources"]])
        props = bad if len(calls) <= bad_attempts[0] else route(FROM, TO)
        out[1] = {"composition_id": "RouteTrace", "narration": out[1]["narration"], "props": props,
                  "citations": out[1]["citations"]}
        return {"thesis": "t", "scenes": out}

    return answer, calls


def test_an_unknown_place_goes_back_for_a_rewrite_and_then_passes(conn):
    answer, calls = script(1, bad=route("Quillby, United Kingdom", TO))
    model = Model({"scene_script": answer})
    a = seed(conn, QUILL, "Vellum tolls at the Quillby lock")
    run(conn, model)
    assert video(conn, a)["state"] == "voicing"
    assert "not in the gazetteer" in str(calls[1]["faults"])
    assert [r.task for r in model.requests].count("judge_script") == 1  # the bad draft was not judged
    stored = manifest.load(conn, a)["scenes"][1]["props"]
    assert stored["places"][0]["at"] == [-4.2333, 57.4671]


def test_a_figure_with_no_source_trips_the_quality_breaker_after_two_rewrites(conn):
    answer, calls = script(9, bad=route(FROM, TO, stat={"value": 42, "unit": "miles"}))
    model = Model({"scene_script": answer})
    a = seed(conn, QUILL, "Vellum tolls at the Quillby lock")
    assert run(conn, model)[-1] == "hold:quality_floor"
    assert len(calls) == 3 and "judge_script" not in [r.task for r in model.requests]
    assert "42 is in no cited source" in str(critiques(conn, a, "script")[-1]["notes"])
    assert "untraceable" in video(conn, a)["hold_reason"]
