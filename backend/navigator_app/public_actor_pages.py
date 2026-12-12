"""Bounded actor collections over the accepted public projection; no canonical writes."""
import json
from collections import defaultdict
from functools import lru_cache
from urllib.parse import quote

from .attribution_quality import identity_issue, person_boundary
from .db import connect
from .participation_vocabulary import participation_role_reference, recorded_participation_roles
from .public_catalog_context import catalogue_path, decoded
from .public_actor_relations import relation_page
from .public_query_cache import snapshot_cached

SCHEMA = "release_1_5_public"


def actor_date(row, actor_type):
    """Keep the supplied wording and distinguish a life date from an activity."""
    kind = str(row.get("anchor_code") or "activity").removeprefix("anchetype:")
    start = row.get("start_date") or row.get("start_year")
    end = row.get("end_date") or row.get("end_year")
    bounds = list(dict.fromkeys(str(bound) for bound in (start, end) if bound is not None))
    return {
        "id": row["temporality_mdvs_id"], "kind": kind,
        "criticality": "vital" if actor_type == "person" and kind in {"birth", "death"} else "context",
        "label": row.get("anchor_label") or "Documented date",
        "display": row.get("raw_expression") or "–".join(bounds) or None,
        "start": row.get("start_date"), "end": row.get("end_date"),
        "startYear": row.get("start_year"), "endYear": row.get("end_year"),
    }


def _source_link(row):
    return {"source": row["source_key"].removeprefix("src:"),
            "sourceRecordId": row["source_record_id"],
            "sourceUrl": "/source/" + quote(row["source_record_id"], safe="")}


def _conflict_target(mdvs_id):
    # Match the actor and the ambiguity on the same participant.
    return json.dumps([{"targetId": mdvs_id, "sourceNativeEvidence": {
        "identityCorrespondence": "conflicting_canonical_targets"}}])


def relationship(mdvs_id, row, attributions):
    url = catalogue_path(row["mdvs_id"], "organs")
    return {"id": f"{mdvs_id}:{row['mdvs_id']}", "direction": "outgoing",
            "relationType": "builder_association", "relationLabel": "Builder association",
            "label": row["label"], "relationship": "Builder association", "kind": "Organ",
            "mdvsId": row["mdvs_id"], "entityPageUrl": url,
            "relatedLabel": row["label"], "relatedMdvsId": row["mdvs_id"], "relatedUrl": url,
            "assertionCount": int(row["assertion_count"]), "attributions": attributions,
            "evidenceSummary": f"{row['assertion_count']} source assertion(s)."}


def add_role_links(attributions):
    for attribution in attributions:
        if role := participation_role_reference(attribution.get("role")):
            attribution["participationRole"] = role
    return attributions


def mention_rows(rows):
    mentions = {}
    for row in rows:
        source = row["source_record_id"]
        mention = mentions.setdefault(source, {
            "sourceRecordId": source, "sourceFamily": row["source_key"].removeprefix("src:"),
            "sourceIdentifier": source.rsplit(":", 1)[-1],
            "sourcePageUrl": f"/source/{quote(source, safe='')}",
            "sourceUrl": row["source_url"], "originalSourceUrl": row["source_url"],
            "relationshipCount": 0, "relatedItems": [],
        })
        mention["relationshipCount"] += row["assertion_count"]
        mention["relatedItems"].append({"label": row["label"],
            "url": catalogue_path(row["organ_mdvs_id"], "organs"),
            "kind": "Organ", "relationship": "Documented involvement"})
    return list(mentions.values())


class PublicActorPagesMixin:
    @lru_cache(maxsize=1)
    def _has_actor_event_lookup(self):
        with connect(self.settings) as conn:
            row = conn.execute("SELECT to_regclass(%(index)s) AS name", {
                "index": f"{SCHEMA}.documented_event_context_participant_target_gin"}).fetchone()
        return bool(row and row["name"])

    def _actor_event_evidence(self, mdvs_id):
        if not self._has_actor_event_lookup() or not self._has_actor_directory():
            return None
        with connect(self.settings) as conn:
            counts = conn.execute(f"""
                WITH matched AS MATERIALIZED (
                    SELECT e.source_record_id, c.participants_json::jsonb AS participants
                    FROM {SCHEMA}.documented_event_context c
                    JOIN {SCHEMA}.documented_event e USING (event_id)
                    WHERE c.participants_json::jsonb @> %(participant)s::jsonb
                )
                SELECT count(*) AS event_count, count(distinct source_record_id) AS source_count,
                       count(*) FILTER (WHERE participants @> %(conflict)s::jsonb) AS conflict_count,
                       ARRAY(SELECT DISTINCT lower(btrim(p.value->>'role')) AS code
                             FROM matched m
                             CROSS JOIN LATERAL jsonb_array_elements(m.participants) p(value)
                             WHERE p.value->>'targetId'=%(id)s
                               AND lower(btrim(p.value->>'role'))=ANY(%(roles)s)
                             ORDER BY code) AS role_codes
                FROM matched
                """, {"participant": json.dumps([{"targetId": mdvs_id}]), "id": mdvs_id,
                      "conflict": _conflict_target(mdvs_id),
                      "roles": recorded_participation_roles()}).fetchone()
            directory = conn.execute(f"""SELECT source_record_count FROM {SCHEMA}.actor_directory_entry
                WHERE entry_kind='canonical_actor' AND entry_id=%(id)s""", {"id": mdvs_id}).fetchone()
        references = [participation_role_reference(role) for role in counts["role_codes"]]
        return {"eventCount": int(counts["event_count"]), "sourceRecordCount": int(counts["source_count"]),
                "conflictingIdentityCount": int(counts["conflict_count"]),
                **({"participationRoles": references} if references else {}),
                "combinedSourceRecordCount": int(directory["source_record_count"]) if directory else None,
                "directoryUrl": f"/events?participant={quote(mdvs_id, safe='')}",
                "apiUrl": f"/api/events?participant={quote(mdvs_id, safe='')}",
                "scope": "Events linked to this profile. Source records can overlap builder mentions, and separate accounts can describe the same event."}

    def _actor_relationships(self, mdvs_id, rows):
        """Resolve roles in batches, never assigning an organ's dates to a builder."""
        if not rows:
            return []
        links = self._organ_attributions([row["mdvs_id"] for row in rows], mdvs_id)
        return [relationship(mdvs_id, row, links[mdvs_id, row["mdvs_id"]]) for row in rows]

    def _organ_attributions(self, organs, actor_id=None):
        """One bounded batch, keyed by both endpoints in either direction."""
        params = {"id": actor_id, "organs": organs}
        participant_filter = "p.value->>'targetId'=%(id)s" if actor_id else "p.value->>'targetId' IS NOT NULL"
        builder_filter = "actor_mdvs_id=%(id)s" if actor_id else "actor_mdvs_id IS NOT NULL"
        has_events = self._has_catalog_context()
        with connect(self.settings) as conn:
            # Start with the page's organs even if the participant GIN index
            # is unavailable. Avoid a corpus-wide search for each person.
            events = conn.execute(f"""
                WITH selected AS MATERIALIZED (
                    SELECT event_id,organ_mdvs_id,source_key,source_record_id,date_values_json
                    FROM {SCHEMA}.documented_event WHERE organ_mdvs_id=ANY(%(organs)s)
                )
                SELECT e.*,p.value AS participant
                FROM selected e JOIN {SCHEMA}.documented_event_context c USING(event_id)
                CROSS JOIN LATERAL jsonb_array_elements(c.participants_json::jsonb)
                    WITH ORDINALITY AS p(value,position)
                WHERE {participant_filter}
                ORDER BY e.organ_mdvs_id,e.event_id,p.position
                """, params).fetchall() if has_events else []
            assertions = conn.execute(f"""
                SELECT assertion_id, organ_mdvs_id, actor_mdvs_id, source_key, source_record_id, relation_role
                FROM {SCHEMA}.organ_builder_assertion
                WHERE {builder_filter} AND organ_mdvs_id=ANY(%(organs)s)
                ORDER BY organ_mdvs_id,source_record_id,assertion_id
                """, params).fetchall()
        links = defaultdict(list)
        bounds = self.actor_vital_bounds if events and self._has_entity_exports() else {}
        for event in events:
            participant = decoded(event["participant"], {})
            actor = participant["targetId"]
            status = identity_issue(participant, decoded(event["date_values_json"], []), bounds.get(actor),
                                    use_references=self.source_release_version == "1.6.0")
            date = self._event_summary(event)["when"]["rawExpression"]
            links[actor, event["organ_mdvs_id"]].append({
                **_source_link(event),
                "eventUrl": "/events/" + quote(event["event_id"], safe=""),
                **({"role": participant["role"]} if participant.get("role") else {}),
                **({"date": date} if date else {}),
                **({"status": status} if status else {}),
            })
        # These assertions have their own source and role, but no event date.
        for assertion in assertions:
            links[actor_id or assertion["actor_mdvs_id"], assertion["organ_mdvs_id"]].append({
                **_source_link(assertion), "assertionId": assertion["assertion_id"],
                "role": assertion["relation_role"],
            })
        return links

    def _actor_identity_context(self, mdvs_id, actor_type, event_evidence, relationships, counts):
        if event_evidence is not None:
            conflict = event_evidence["conflictingIdentityCount"] > 0
        elif counts and counts["relationshipCount"] and self._has_catalog_context():
            # Some installations have no participant index. Probe a bounded
            # set via organ links. A miss cannot establish a conflict-free profile.
            with connect(self.settings) as conn:
                row = conn.execute(f"""
                    WITH linked AS MATERIALIZED (
                        SELECT organ_mdvs_id FROM {SCHEMA}.organ_builder
                        WHERE actor_mdvs_id=%(id)s ORDER BY organ_mdvs_id LIMIT 32
                    ), sample AS MATERIALIZED (
                        SELECT e.event_id FROM linked JOIN {SCHEMA}.documented_event e USING(organ_mdvs_id)
                        ORDER BY e.event_id LIMIT 128
                    )
                    SELECT EXISTS (
                        SELECT 1 FROM sample s JOIN LATERAL (
                            SELECT participants_json FROM {SCHEMA}.documented_event_context
                            WHERE event_id=s.event_id LIMIT 1
                        ) c ON true WHERE c.participants_json::jsonb @> %(conflict)s::jsonb
                    ) AS found""", {"id": mdvs_id, "conflict": _conflict_target(mdvs_id)}).fetchone()
                conflict = row["found"]
        else:
            conflict = any(item.get("status") for rel in relationships for item in rel["attributions"])
        if not conflict:
            return {}
        context = {"hasConflictingIdentity": True}
        if actor_type == "person" and self.source_release_version == "1.6.0" and (boundary := person_boundary(mdvs_id)):
            year, url = boundary
            context["referenceBoundary"] = {"kind": "death", "year": year, "url": url}
        return context

    def _actor_collection_summary(self, mdvs_id):
        with connect(self.settings) as conn:
            relationships = conn.execute(f"""
                SELECT count(*) AS total, coalesce(sum(b.assertion_count),0) AS evidence
                FROM {SCHEMA}.organ_builder b JOIN {SCHEMA}.organ o ON o.mdvs_id=b.organ_mdvs_id
                WHERE b.actor_mdvs_id=%(id)s""", {"id": mdvs_id}).fetchone()
            sources = conn.execute(f"""
                SELECT a.source_key, count(distinct a.source_record_id) AS total
                FROM {SCHEMA}.organ_builder_assertion a
                JOIN {SCHEMA}.source_membership s ON s.source_record_id=a.source_record_id
                JOIN {SCHEMA}.organ o ON o.mdvs_id=a.organ_mdvs_id
                WHERE a.actor_mdvs_id=%(id)s GROUP BY a.source_key ORDER BY a.source_key
                """, {"id": mdvs_id}).fetchall()
        return {"relationshipCount": int(relationships["total"]),
                "evidenceCount": int(relationships["evidence"]),
                "sourceRecordCount": sum(int(row["total"]) for row in sources),
                "sourceCollections": [{"source": row["source_key"].removeprefix("src:"),
                                       "count": int(row["total"])} for row in sources]}

    @snapshot_cached
    def actor_collection_page(self, actor_id, collection, *, query="", limit=100, offset=0):
        if collection not in {"mentions", "relationships", "musixplora"}:
            raise ValueError("unknown actor collection")
        if not 1 <= limit <= 100 or not 0 <= offset <= 1_000_000 or len(query) > 200:
            raise ValueError("invalid actor pagination")
        resolved = self._resolve_actor_mdvs_id(actor_id)
        if not resolved:
            return None
        mdvs_id = resolved[0]
        params = {"id": mdvs_id, "query": query.strip().lower(), "limit": limit, "offset": offset}
        if collection == "musixplora":
            items, total = relation_page(self, params)
            return {"items": items, "total": total, "limit": limit, "offset": offset,
                    "query": query.strip(), "actorMdvsId": mdvs_id,
                    "hasMore": offset + len(items) < total}
        with connect(self.settings) as conn:
            if collection == "relationships":
                base = f"""FROM {SCHEMA}.organ_builder b
                    JOIN {SCHEMA}.organ o ON o.mdvs_id=b.organ_mdvs_id
                    WHERE b.actor_mdvs_id=%(id)s AND (%(query)s='' OR
                    strpos(lower(coalesce(o.label,'') || ' ' || o.mdvs_id || ' Builder association Organ'),%(query)s)>0)"""
                total = conn.execute(f"SELECT count(*) AS total {base}", params).fetchone()["total"]
                rows = conn.execute(f"""SELECT o.mdvs_id,o.label,b.assertion_count {base}
                    ORDER BY lower(o.label),o.mdvs_id LIMIT %(limit)s OFFSET %(offset)s""", params).fetchall()
            else:
                # Page distinct source records first, then retain every related item for those records.
                base = f"""FROM {SCHEMA}.organ_builder_assertion a
                    JOIN {SCHEMA}.source_membership s ON s.source_record_id=a.source_record_id
                    JOIN {SCHEMA}.organ o ON o.mdvs_id=a.organ_mdvs_id
                    WHERE a.actor_mdvs_id=%(id)s AND (%(query)s='' OR
                    strpos(lower(a.source_record_id || ' ' || a.source_key || ' ' ||
                        coalesce(o.label,'') || ' ' || o.mdvs_id || ' Organ Documented involvement'),%(query)s)>0)"""
                total = conn.execute(f"SELECT count(distinct a.source_record_id) AS total {base}", params).fetchone()["total"]
                rows = conn.execute(f"""WITH selected AS (
                    SELECT a.source_record_id,min(a.source_key) AS source_key {base}
                    GROUP BY a.source_record_id ORDER BY source_key,a.source_record_id
                    LIMIT %(limit)s OFFSET %(offset)s)
                    SELECT a.source_record_id,a.source_key,a.organ_mdvs_id,o.label,s.source_url,
                           count(*) AS assertion_count
                    FROM selected p JOIN {SCHEMA}.organ_builder_assertion a ON a.source_record_id=p.source_record_id
                    JOIN {SCHEMA}.source_membership s ON s.source_record_id=a.source_record_id
                    JOIN {SCHEMA}.organ o ON o.mdvs_id=a.organ_mdvs_id
                    WHERE a.actor_mdvs_id=%(id)s
                    GROUP BY a.source_record_id,a.source_key,a.organ_mdvs_id,o.label,s.source_url
                    ORDER BY a.source_key,a.source_record_id,a.organ_mdvs_id""", params).fetchall()
        items = self._actor_relationships(mdvs_id, rows) if collection == "relationships" else mention_rows(rows)
        if collection == "relationships":
            for item in items:
                add_role_links(item["attributions"])
        return {"items": items, "total": int(total), "limit": limit, "offset": offset,
                "query": query.strip(), "actorMdvsId": mdvs_id,
                "hasMore": offset + len(items) < int(total)}
