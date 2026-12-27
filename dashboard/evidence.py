import duckdb

import scoring
from scoring.sql import num, rows, safe


def score_event(con: duckdb.DuckDBPyConnection, event_id: str, cc: str) -> dict:
    eid = "".join(ch for ch in str(event_id) if ch.isdigit())
    if not eid:
        return {
            "error": "no_event",
            "channels": scoring.CHANNEL_META,
            "target": None,
            "candidates": [],
            "coverage": 0.0,
        }

    tgt = con.execute(f"""
        SELECT GlobalEventID, day, EventRootCode, QuadClass, GoldsteinScale,
               Actor1Name, Actor2Name, SOURCEURL, precursor_ids
        FROM events
        WHERE GlobalEventID = {eid}
        ORDER BY day, GlobalEventID
        LIMIT 1
    """).fetchone()

    if tgt is None:
        return {
            "error": "not_found",
            "channels": scoring.CHANNEL_META,
            "target": None,
            "candidates": [],
            "coverage": 0.0,
        }

    t_day = int(num(tgt[1]))
    t_rc = str(tgt[2]).zfill(2) if tgt[2] else "00"
    t_prec = str(tgt[8]) if tgt[8] else ""
    t_tokens = scoring.actor_tokens(tgt[5], tgt[6])

    target = {
        "id": str(int(num(tgt[0]))),
        "date": str(t_day),
        "root_code": t_rc,
        "root_label": scoring.ROOT_LABEL.get(t_rc, t_rc),
        "quad": str(tgt[3]) if tgt[3] else "",
        "goldstein": round(num(tgt[4]), 2),
        "actor1": str(tgt[5]) if tgt[5] else "",
        "actor2": str(tgt[6]) if tgt[6] else "",
        "url": str(tgt[7]) if tgt[7] else "",
    }

    # Which (day, root code) groups the pipeline already linked as precursors.
    documented_groups = set()
    prec_ids = [p.strip() for p in t_prec.split(",") if p.strip().isdigit()][:20]
    if prec_ids:
        id_list = ",".join(prec_ids)
        for r in rows(
            con.execute(f"""
            SELECT day, COALESCE(NULLIF(EventRootCode, ''), '00') AS rc
            FROM events
            WHERE GlobalEventID IN ({id_list})
            ORDER BY day, rc
        """)
        ):
            documented_groups.add((int(num(r["day"])), str(r["rc"]).zfill(2)))

    # Weight actor overlap by how rare each name is in the corpus, so a match
    # on "SAMYUKTA KISAN MORCHA" counts far more than one on "UNITED".
    tok_idf = scoring.token_idf(con, sorted(t_tokens))
    probe = scoring.pick_probes(tok_idf)
    idf_sum = sum(tok_idf[t]["idf"] for t in probe) or 1.0
    # Candidate groups: one per (day, root code) in the preceding window.
    lo = t_day - scoring.CAUSAL_WINDOW_DAYS
    cands = scoring.candidate_groups(con, cc, lo, t_day, probe)

    raw_events = int(
        num(
            con.execute(f"""
        SELECT COUNT(*) FROM events
        WHERE ActionGeo_CountryCode = '{safe(cc)}'
          AND day >= {lo} AND day < {t_day}
    """).fetchone()[0]
        )
    )

    n_groups = len(cands)
    cands = [r for r in cands if int(num(r["n"])) >= scoring.MIN_GROUP_EVENTS]

    midx = scoring.matrix_index(scoring.matrix_rows(con, cc))

    scored = []
    for r in cands:
        ch, feat = scoring.channels.score(
            r,
            target_rc=t_rc,
            matrix_index=midx,
            probe=probe,
            token_idf=tok_idf,
            idf_sum=idf_sum,
            documented_groups=documented_groups,
        )
        z, conf = scoring.fuse(ch)
        why = scoring.channels.explain(
            feat,
            target_rc=t_rc,
            probe=probe,
            token_idf=tok_idf,
        )
        c_day, c_rc = feat["c_day"], feat["c_rc"]
        stat, suff, domains, hits = feat["stat"], feat["suff"], feat["domains"], feat["hits"]
        grade, rule = scoring.grade(
            feat["documented"],
            feat["corroboration"],
            feat["prior"],
            feat["contrastive"],
            feat["actors"],
            suff,
            conf,
            domains,
        )
        qmap = {w["key"]: w["question"] for w in why}
        terms = scoring.terms(ch, qmap)

        scored.append(
            {
                "group_id": f"{c_day}-{c_rc}",
                "_rc": c_rc,
                "rep_id": str(int(num(r["rep_id"]))),
                "date": str(c_day),
                "lag_days": max(t_day - c_day, 0),
                "root_code": c_rc,
                "root_label": scoring.ROOT_LABEL.get(c_rc, c_rc),
                "event_count": int(num(r["n"])),
                "domains": domains,
                "avg_goldstein": round(num(r["avg_g"]), 2),
                "actor_hits": {t: hits[t] for t in probe},
                "channels": ch,
                "confidence": round(conf, 4),
                "grade": grade,
                "sufficiency": round(num(stat.get("sufficiency")), 3),
                "necessity": round(num(stat.get("necessity")), 3),
                "lift": round(num(stat.get("lift")), 3),
                "trace": {
                    "why": why,
                    "terms": terms,
                    "intercept": scoring.CAUSAL_INTERCEPT,
                    "z": round(z, 3),
                    "grade_rule": rule,
                    # Same code both sides: cause and effect spike days are the same
                    # set, so sufficiency and necessity are structurally identical
                    # and this channel measures recurrence, not a distinct relation.
                    "self_pair": c_rc == t_rc,
                },
            }
        )

    # The same event type recurring on five different days is one candidate
    # cause seen five times, not five causes. Keep each type at its best lag.
    scored.sort(key=lambda c: (-c["confidence"], c["lag_days"], c["date"], c["root_code"]))
    best = {}
    for c in scored:
        best.setdefault(c["_rc"], c)
    scored = sorted(best.values(), key=lambda c: (-c["confidence"], c["lag_days"], c["root_code"]))
    for c in scored:
        c.pop("_rc", None)

    counts = {}
    for c in scored:
        counts[c["grade"]] = counts.get(c["grade"], 0) + 1

    # How much of the explanation rests on links we would actually stand behind.
    kept = [c for c in scored if c["grade"] in ("confirmed", "reported", "pattern")]
    coverage = (
        (sum(c["confidence"] for c in kept) / sum(c["confidence"] for c in scored))
        if scored
        else 0.0
    )

    return {
        "country": cc,
        "target": target,
        "retrieval": {
            "window_from": lo,
            "window_to": t_day,
            "raw_events": raw_events,
            "groups": n_groups,
            "kept": len(cands),
            "deduped": len(scored),
            "min_group": scoring.MIN_GROUP_EVENTS,
            "actor_probe": probe,
            "actor_tokens": [
                {
                    "token": t,
                    "df": tok_idf[t]["df"],
                    "share": round(tok_idf[t]["share"], 5),
                    "idf": round(tok_idf[t]["idf"], 2),
                    "used": t in probe,
                    "reason": (
                        "selected"
                        if t in probe
                        else "never appears in the corpus"
                        if tok_idf[t]["df"] == 0
                        else f"too common — in {tok_idf[t]['share'] * 100:.1f}% of events"
                        if tok_idf[t]["share"] > scoring.ACTOR_MAX_SHARE
                        else "usable but not among the rarest"
                    ),
                }
                for t in sorted(tok_idf, key=lambda x: (-tok_idf[x]["idf"], x))
            ],
        },
        "channels": scoring.CHANNEL_META,
        "weights": scoring.CAUSAL_W,
        "intercept": scoring.CAUSAL_INTERCEPT,
        "window_days": scoring.CAUSAL_WINDOW_DAYS,
        "candidates": scored[:14],
        "grade_counts": counts,
        "coverage": round(coverage, 3),
        "calibrated": False,
    }
