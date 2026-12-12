"""Bound the expensive date projection to an actor's own event records."""
import json


def participant_page(conn, schema, actor_id, indexed, date_join, where, sort, params):
    # Some releases have no jsonb GIN index. In that case parse only rows
    # containing the literal canonical ID, then verify the exact participant
    # field (other occurrences can be citations or superseded identities).
    predicate = "c.participants_json::jsonb @> %(participant_match)s::jsonb"
    if not indexed:
        predicate = (f"case when strpos(c.participants_json::text, %(actor_id)s)>0 "
                     f"then {predicate} else false end")
    params = {**params, "actor_id": actor_id, "participant_match": json.dumps([{"targetId": actor_id}])}
    year = "dates.year_start" if sort == "oldest" else "dates.year_end"
    direction = "asc" if sort == "oldest" else "desc"
    type_key = "coalesce(e.controlled_event_type,e.source_event_type)" if sort == "type" else "null::text"
    order = ("p.sort_type, " if sort == "type" else "") + f"p.sort_year {direction} nulls last, p.event_id"
    # Count and page share the same narrow projection, including the empty
    # page after the last result. Full records are loaded for this page only.
    rows = conn.execute(f"""
        with participating as materialized (
            select c.event_id from {schema}.documented_event_context c where {predicate}
        ), matches as materialized (
            select e.event_id, {year} as sort_year, {type_key} as sort_type
            from participating a join {schema}.documented_event e on e.event_id=a.event_id
            {date_join} {where}
        )
        select counted.total as _matched_event_count, e.*, o.label as organ_label
        from (select count(*)::int as total from matches) counted
        left join lateral (
            select p.* from matches p order by {order} limit %(limit)s offset %(offset)s
        ) p on true
        left join {schema}.documented_event e on e.event_id=p.event_id
        left join {schema}.organ o on o.mdvs_id=e.organ_mdvs_id
        order by {order}""", params).fetchall()
    return rows[0]["_matched_event_count"], [
        {key: value for key, value in row.items() if key != "_matched_event_count"}
        for row in rows if row["event_id"] is not None
    ]
