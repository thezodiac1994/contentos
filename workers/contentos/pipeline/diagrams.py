"""The guard on maps and diagrams: what a model may state as a place or a figure.

A model names places; coordinates come from the gazetteer. A figure shown on screen must appear in the text
of a source the scene cites, or be the result of a calculation the script declares and code can redo.
"""
from __future__ import annotations

import math
import re
from typing import Literal

from jsonschema import Draft202012Validator
from pydantic import BaseModel, ConfigDict, Field

from contentos.numbers import numbers
from contentos.pipeline import manifest
from contentos.pipeline.gazetteer import Gazetteer, Place, UnknownPlace

SOURCE_TEXT = ("title", "excerpt", "text", "notes")
_NAME = {"type": "string", "minLength": 1, "description": "'Town, Country' as in a gazetteer"}
_NAMES = {"type": "array", "items": _NAME}
_UNIT_INTERVAL = {"type": "number", "minimum": 0, "maximum": 1}


def _route_trace_draft() -> dict:
    drawn = manifest.props_schemas()["RouteTrace"]["properties"]
    return {
        "type": "object", "additionalProperties": False, "required": ["places", "routes", "camera"],
        "properties": {
            "title": drawn["title"],
            "places": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["name"],
                "properties": {"name": _NAME, "side": drawn["places"]["items"]["properties"]["side"]}}},
            "routes": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["via"],
                "properties": {"via": {**_NAMES, "minItems": 2}, "style": {"enum": ["primary", "ghost"]},
                               "draw": drawn["routes"]["items"]["properties"]["draw"]}}},
            "camera": {"type": "array", "minItems": 1, "items": {
                "type": "object", "additionalProperties": False, "required": ["t", "focus"],
                "properties": {"t": _UNIT_INTERVAL, "focus": {**_NAMES, "minItems": 1}}}},
            "highlight": drawn["highlight"],
            "stat": drawn["stat"],
        },
    }


def draft_schema(composition_id: str) -> dict | None:
    """The props the script model writes. Differs from what is drawn only where geography is involved."""
    if composition_id == "RouteTrace":
        return _route_trace_draft()
    return manifest.props_schemas().get(composition_id)


def draft_errors(composition_id: str, props: dict) -> list[str]:
    if composition_id != "RouteTrace":
        return manifest.props_errors(composition_id, props)
    return [f"RouteTrace props: {e.message}"
            for e in Draft202012Validator(_route_trace_draft()).iter_errors(props)]


def _label(name: str) -> str:
    return name.split(",")[0].strip()


def _is_drawn(props: dict) -> bool:
    return all("at" in p for p in props.get("places", [])) and all("points" in r for r in props["routes"])


def resolve(composition_id: str, props: dict, gazetteer: Gazetteer) -> tuple[dict, list[str]]:
    """Put gazetteer coordinates into a draft map. A draft with faults comes back unchanged."""
    if composition_id != "RouteTrace":
        return props, []
    faults: list[str] = []

    def find(name: str) -> Place | None:
        try:
            return gazetteer.find(name)
        except UnknownPlace as e:
            if str(e) not in faults:
                faults.append(str(e))
            return None

    places = [(p, find(p["name"])) for p in props["places"]]
    routes = [(r, [find(n) for n in r["via"]]) for r in props["routes"]]
    camera = [(k, [find(n) for n in k["focus"]]) for k in props["camera"]]
    if faults:
        return props, faults
    drawn = {k: v for k, v in props.items() if k not in ("places", "routes", "camera")}
    drawn["places"] = [{**p, "name": _label(p["name"]), "at": found.at} for p, found in places]
    drawn["routes"] = [{**{k: v for k, v in r.items() if k != "via"}, "points": [f.at for f in found]}
                       for r, found in routes]
    drawn["camera"] = [{"t": k["t"], **_frame(found)} for k, found in camera]
    return drawn, []


def _frame(places: list[Place]) -> dict:
    """A centre and a longitude span that hold these places in a 16:9 frame, with room around them."""
    lons, lats = [p.lon for p in places], [p.lat for p in places]
    center = [(min(lons) + max(lons)) / 2, (min(lats) + max(lats)) / 2]
    stretched = (max(lats) - min(lats)) / max(0.2, math.cos(math.radians(center[1])))
    span = max(4.0, 1.8 * (max(lons) - min(lons)), 1.8 * 16 / 9 * stretched)
    return {"center": [round(c, 4) for c in center], "span": round(min(span, 360.0), 2)}


def as_draft(composition_id: str, props: dict) -> dict:
    """A stored map as shown back to the model for a rewrite: names, without coordinates."""
    if composition_id != "RouteTrace" or not _is_drawn(props):
        return props
    kept = {k: v for k, v in props.items() if k in ("title", "highlight", "stat")}
    return {**kept, "places": [{"name": p["name"]} for p in props["places"]]}


def map_faults(composition_id: str, props: dict, gazetteer: Gazetteer) -> list[str]:
    """Every coordinate in a drawn map must be the gazetteer's."""
    if composition_id != "RouteTrace":
        return []
    if not _is_drawn(props):
        _, faults = resolve(composition_id, props, gazetteer)
        return faults or ["the map was not placed from the gazetteer"]
    faults = [f"{p['name']} is not where the gazetteer puts it" for p in props["places"]
              if not gazetteer.has_point(p["name"], p["at"])]
    if any(not gazetteer.has_coordinates(at) for r in props["routes"] for at in r["points"]):
        faults.append("a route passes through a point that is not in the gazetteer")
    return faults


# -- figures ---------------------------------------------------------------------------------------

Operation = Literal["sum", "difference", "product", "ratio", "percent", "percent_change", "mean",
                    "km_to_miles", "miles_to_km", "m_to_feet", "feet_to_m", "distance_km", "distance_miles"]
KM_PER_MILE, M_PER_FOOT = 1.609344, 0.3048


class Operand(BaseModel):
    """A figure with the source that states it, an earlier result (no source), or a place for distances."""

    model_config = ConfigDict(extra="forbid")

    value: float | None = None
    source: str | None = None
    place: str | None = None


class Calculation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Operation
    inputs: list[Operand] = Field(min_length=1)
    result: float


def _great_circle_km(a: Place, b: Place) -> float:
    la, lb = math.radians(a.lat), math.radians(b.lat)
    h = (math.sin((lb - la) / 2) ** 2
         + math.cos(la) * math.cos(lb) * math.sin(math.radians(b.lon - a.lon) / 2) ** 2)
    return 2 * 6371.0088 * math.asin(math.sqrt(h))


def _compute(op: str, v: list[float]) -> float:
    two = {"difference": lambda a, b: a - b, "ratio": lambda a, b: a / b,
           "percent": lambda a, b: 100 * a / b, "percent_change": lambda a, b: 100 * (b - a) / a}
    one = {"km_to_miles": 1 / KM_PER_MILE, "miles_to_km": KM_PER_MILE, "m_to_feet": 1 / M_PER_FOOT,
           "feet_to_m": M_PER_FOOT}
    if op in two:
        a, b = v
        return two[op](a, b)
    if op in one:
        (a,) = v
        return a * one[op]
    return {"sum": sum, "product": math.prod, "mean": lambda x: sum(x) / len(x)}[op](v)


def _rounds_to(exact: float, shown: float) -> bool:
    """True when `shown` is `exact` rounded to the decimals `shown` is written with."""
    text = f"{shown:.10f}".rstrip("0")
    decimals = len(text.split(".")[1])
    return abs(exact - shown) <= 0.5 * 10 ** -decimals + 1e-9


def _figures(source: dict) -> set[float]:
    text = " ".join(str(source.get(k) or "") for k in SOURCE_TEXT)
    literals = {float(n.replace(",", "")) for n in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", text)}
    return literals | set(numbers(text))


def _declared(calculations: list[dict], cited: dict[str, set[float]], gazetteer: Gazetteer) -> tuple[set, list]:
    results: set[float] = set()
    faults: list[str] = []
    for c in calculations:
        name = f"calculation {c['op']} = {c['result']:g}"
        try:
            if c["op"].startswith("distance_"):
                places = [gazetteer.find(i["place"] or "") for i in c["inputs"]]
                exact = sum(_great_circle_km(a, b) for a, b in zip(places, places[1:]))
                if len(places) < 2:
                    raise UnknownPlace("a distance needs two places")
                exact /= KM_PER_MILE if c["op"] == "distance_miles" else 1
            else:
                values = []
                for i in c["inputs"]:
                    value, source = i.get("value"), i.get("source")
                    known = cited.get(source, set()) if source else results
                    if value is None or value not in known:
                        where = f"in cited source {source}" if source else "an earlier result"
                        raise ValueError(f"the input {value} is not {where}")
                    values.append(value)
                exact = _compute(c["op"], values)
        except (UnknownPlace, ValueError, ZeroDivisionError) as e:
            faults.append(f"{name}: {e}")
            continue
        if _rounds_to(exact, c["result"]):
            results.add(c["result"])
        else:
            faults.append(f"{name}: it comes to {exact:.2f}")
    return results, faults


def _shown_figures(composition_id: str, props: dict) -> list[float]:
    if composition_id == "ChapterCard":
        props = {"title": props.get("title")}  # the chapter number is layout, not a claim
    found = numbers(" . ".join(manifest.visible_text(composition_id, props)))
    if composition_id == "AnimatedChart":
        found += [b["value"] for b in props["bars"]]
    elif composition_id == "NumberCounter":
        found.append(props["value"])
    elif composition_id == "AnnotatedIllustration":
        found += [v for r in props.get("readouts", []) for v in (r["from"], r["to"]) if v]
    elif composition_id == "RouteTrace" and props.get("stat"):
        found.append(props["stat"]["value"])
    return sorted({abs(float(v)) for v in found})


def figure_faults(composition_id: str, props: dict, citations: list[str], calculations: list[dict],
                  sources: dict[str, dict], gazetteer: Gazetteer) -> list[str]:
    cited = {url: _figures(sources[url]) for url in citations if url in sources}
    results, faults = _declared(calculations, cited, gazetteer)
    # "Three dates" over three dates counts what is on screen; it needs no source.
    counts = {float(len(v)) for v in props.values() if isinstance(v, list)}
    traced = results.union(counts, *cited.values())
    return faults + [f"the figure {v:g} is in no cited source and no declared calculation"
                     for v in _shown_figures(composition_id, props) if v not in traced]
