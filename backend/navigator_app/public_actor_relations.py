"""Direct musiXplora statements in the public POD, with independently resolved endpoints."""

from functools import lru_cache

from .db import connect
from .vocabulary_editions import load_edition


@lru_cache(maxsize=1)
def _relation_terms():
    vocab, _ = load_edition("musixplora")
    return {
        term["id"]: term["labels"]
        for scheme in vocab["schemes"] if scheme["id"] == "relationship-role"
        for term in scheme["concepts"]
    }


def _connection(row):
    # The source direction is preserved. The term describes the neighbour from
    # the starting record's perspective (e.g. parent for an incoming has_child).
    direction = row["direction"]
    code = row["role_key"]
    labels = _relation_terms().get(code)
    return {
        "id": row["edge_id"], "direction": direction,
        "source": row["source_mxp_id"], "target": row["target_mxp_id"],
        "wording": row["generation_label"] or row["role_label"],
        "state": row["decision_state"],
        "labels": labels,
        "term": "/vocab/musixplora/relationship-role/" + code if labels else None,
    }


# Work out the incident edges first, using the two native endpoint indexes.
# An external identifier can occur on multiple records. Never multiply a
# relationship through an ambiguous match or choose an arbitrary actor.
_NEIGHBOURS = """
    WITH anchors AS MATERIALIZED (
        SELECT DISTINCT identifier_value AS mxp
        FROM release_1_5_public.actor_external_identifier own
        WHERE own.actor_mdvs_id=%(id)s AND own.scheme_code='extidtype:musixplora'
          AND NOT EXISTS (
              SELECT 1 FROM release_1_5_public.actor_external_identifier conflict
              WHERE conflict.scheme_code=own.scheme_code
                AND conflict.identifier_value=own.identifier_value AND conflict.actor_mdvs_id<>own.actor_mdvs_id
          )
    ), incident AS MATERIALIZED (
        SELECT r.*, 'out' AS direction, r.target_mxp_id AS peer, r.role_code || '~' || r.generation AS role_key
        FROM anchors a JOIN release_1_5_public.musixplora_relation r ON r.source_mxp_id=a.mxp
        UNION ALL
        SELECT r.*, 'in' AS direction, r.source_mxp_id AS peer, r.role_code || '~' || (-r.generation::int) AS role_key
        FROM anchors a JOIN release_1_5_public.musixplora_relation r ON r.target_mxp_id=a.mxp
    ), linked AS MATERIALIZED (
        SELECT i.*, a.label, a.actor_type, a.mdvs_id, coalesce(a.mdvs_id, 'mxp:' || i.peer) AS node
        FROM incident i
        LEFT JOIN LATERAL (
            SELECT min(e.actor_mdvs_id) AS actor_id
            FROM release_1_5_public.actor_external_identifier e
            WHERE e.scheme_code='extidtype:musixplora' AND e.identifier_value=i.peer
            HAVING count(distinct e.actor_mdvs_id)=1
        ) resolved ON true
        LEFT JOIN release_1_5_public.actor a ON a.mdvs_id=resolved.actor_id
        WHERE a.mdvs_id IS DISTINCT FROM %(id)s
    ), matched AS MATERIALIZED (
        SELECT node, min(lower(label)) AS name FROM linked
        WHERE %(q)s='' OR role_key=ANY(%(roles)s::text[])
            OR strpos(lower(concat_ws(' ', peer, node, label, role_label, generation_label)), %(q)s)>0
        GROUP BY node
    ), visible AS (
        SELECT * FROM matched ORDER BY name, node LIMIT %(limit)s OFFSET %(offset)s
    )
    SELECT counts.total, l.* FROM (SELECT count(*) AS total FROM matched) counts
    LEFT JOIN visible v ON true LEFT JOIN linked l ON l.node=v.node
    ORDER BY v.name, v.node, l.edge_id
"""


def relation_page(repo, params):
    term = params["query"]
    roles = [key for key, names in _relation_terms().items()
             if term and any(term in name.lower() for name in names.values())]
    with connect(repo.settings) as conn:
        rows = conn.execute(_NEIGHBOURS, {**params, "q": term, "roles": roles}).fetchall()
    items = {}
    for row in rows:
        key = row["node"]
        if not key:
            continue
        if key not in items:
            items[key] = {
                "id": key, "mdvsId": row["mdvs_id"], "label": row["label"],
                "kind": row["actor_type"], "nativeId": row["peer"],
                "url": repo._actor_route(row["mdvs_id"], row["actor_type"]) if row["mdvs_id"] else None,
                "connections": [],
            }
        items[key]["connections"].append(_connection(row))
    return list(items.values()), rows[0]["total"]
