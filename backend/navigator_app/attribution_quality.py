"""Read-time qualifications. Never replace a recorded participant or infer a successor."""
from collections import defaultdict
from collections.abc import Mapping
from functools import cached_property
import json
import re

from .db import connect


# A source catalogue key may refer to a workshop and its founder. Only use
# these independent biographical checks for the corresponding pair of keys.
_BOUNDARIES = {
    "MDVS:ENTY:F4A2-9CQ6-6": ("1232", 1933, "https://schuke.de/ueber-uns/firmen-und-familiengeschichte/"),
    "MDVS:ENTY:CBP8-XW8A-A": ("3830", 1981, "https://www.muhleisen.fr/maison-muhleisen/histoire/"),
    "MDVS:ENTY:VH7S-PNB4-4": ("2864", 1896, "https://thv.de/programm/buch/friese-norddeutsche-orgeln-fuenf-generationen"),
    "MDVS:ENTY:D1XA-KK4M-M": ("822", 1988, "https://organindex.de/index.php?title=Kategorie%3AKleuker%2C_Detlef"),
}


def person_boundary(mdvs_id):
    boundary = _BOUNDARIES.get(mdvs_id)
    return boundary[1:] if boundary else None


def vital_bounds(rows):
    """Use only unambiguous exact biographical years, never occupational dates."""
    by_actor = defaultdict(lambda: defaultdict(set))
    for row in rows:
        kind = row["anchor_code"].removeprefix("anchetype:")
        if kind not in {"birth", "death"}:
            continue
        year = row.get("start_year")
        raw = str(row.get("raw_expression") or "").strip()
        exact = (isinstance(year, int) and year == row.get("end_year")
                 and (not raw or re.fullmatch(r"[0-9]{3,4}(?:-\d\d-\d\d)?", raw)
                      and int(raw.split("-")[0]) == year))
        by_actor[row["actor_mdvs_id"]][kind].add(year if exact else None)
    result = {}
    for actor, facts in by_actor.items():
        if any(len(values) != 1 or None in values for values in facts.values()):
            continue
        bounds = {kind: next(iter(values)) for kind, values in facts.items()}
        if bounds.get("birth", 0) <= bounds.get("death", 9999):
            result[actor] = bounds
    return result


class AttributionContext:
    @cached_property
    def actor_vital_bounds(self):
        # The repository belongs to one immutable snapshot. The small authority
        # table is read once per reader, never once per event or participant.
        with connect(self.settings) as conn:
            rows = conn.execute("""
                SELECT t.actor_mdvs_id, t.anchor_code, t.raw_expression, t.start_year, t.end_year
                FROM release_1_5_public.actor_temporal_assertion t
                JOIN release_1_5_public.actor a ON a.mdvs_id=t.actor_mdvs_id
                WHERE a.actor_type='person' AND t.anchor_code IN ('anchetype:birth','anchetype:death')
            """).fetchall()
        return vital_bounds(rows)


def exact_years(dates):
    if isinstance(dates, str):
        dates = json.loads(dates or "[]")
    if not isinstance(dates, list):
        return []
    years = []
    for date in dates:
        if not isinstance(date, Mapping) or date.get("approximate") or date.get("kind") != "exact":
            return []
        year = date.get("startYear")
        if type(year) is not int or year != date.get("endYear") or not 1 <= year <= 9999:
            return []
        years.append(year)
    return years


def attribution_review(participant, dates, bounds=None, *, use_references=True):
    native = participant.get("sourceNativeEvidence") or {}
    actor = participant.get("targetId") or participant.get("mdvsId")
    dates = exact_years(dates)
    if actor and dates:
        bounds = bounds or {}
        for kind, year in bounds.items():
            if (kind == "birth" and max(dates) < year) or (kind == "death" and min(dates) > year):
                return {"issue": "outside_person_lifetime", "boundary": kind,
                        "year": year, "basis": "recorded_vital_date"}
        if use_references and (ref := _BOUNDARIES.get(actor)):
            source_id, year, url = ref
            if (str((native.get("nativeBuilder") or {}).get("nativeId")) == source_id
                    and min(dates) > year and bounds.get("death", year) == year):
                return {"issue": "outside_person_lifetime", "boundary": "death",
                        "year": year, "basis": "external_reference", "url": url}
    if native.get("identityCorrespondence") == "conflicting_canonical_targets":
        return {"issue": "conflicting_canonical_targets", "basis": "source_identifier"}
    return None


def identity_issue(participant, dates, bounds=None, **kwargs):
    return (attribution_review(participant, dates, bounds, **kwargs) or {}).get("issue")
