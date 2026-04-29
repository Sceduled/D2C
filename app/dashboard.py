"""
Analytics queries for the dashboard.
Reads directly from sequences.db — no ORM, raw sqlite3.
"""

import json
import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path

DB_PATH = Path(__file__).parent.parent / "data" / "sequences.db"

_OBJECTION_PATTERNS = {
    "Price":       ["expensive", "costly", "price", "cost", "cheap", "afford", "pricey", "kitna"],
    "Efficacy":    ["work", "effective", "results", "proof", "trust", "genuine", "fake", "really"],
    "Ingredients": ["ingredient", "side effect", "safe", "natural", "chemical", "organic"],
    "Delivery":    ["delivery", "shipping", "days", "when", "fast", "delay", "arrive", "ship"],
    "Competitor":  ["amazon", "flipkart", "myntra", "mamaearth", "wow", "indulekha", "cheaper elsewhere"],
    "Time":        ["busy", "later", "think", "decide", "time", "not now", "maybe"],
}


def _conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def get_metrics() -> dict:
    from app.config import settings
    brand_id = settings.brand_id
    if not DB_PATH.exists():
        return _empty()

    conn = _conn()
    try:
        total = conn.execute(
            "SELECT COUNT(*) FROM sequences WHERE brand_id = ?", (brand_id,)
        ).fetchone()[0]

        suppressed = conn.execute(
            "SELECT COUNT(*) FROM sequences WHERE brand_id = ? AND status = 'suppressed'",
            (brand_id,),
        ).fetchone()[0]

        active = conn.execute(
            "SELECT COUNT(*) FROM sequences WHERE brand_id = ? AND status = 'active'",
            (brand_id,),
        ).fetchone()[0]

        in_conversation = conn.execute(
            "SELECT COUNT(*) FROM sequences WHERE brand_id = ? AND status = 'in_conversation'",
            (brand_id,),
        ).fetchone()[0]

        handed_off = conn.execute(
            "SELECT COUNT(*) FROM sequences WHERE brand_id = ? AND status = 'handed_off'",
            (brand_id,),
        ).fetchone()[0]

        recovery_rate = round(suppressed / total * 100, 1) if total else 0.0

        rev_rows = conn.execute(
            "SELECT intent_json FROM sequences WHERE brand_id = ? AND status = 'suppressed'",
            (brand_id,),
        ).fetchall()
        recovered_revenue = sum(
            json.loads(r["intent_json"]).get("cart_value") or 0 for r in rev_rows
        )

        opt_outs = conn.execute("SELECT COUNT(*) FROM blacklist").fetchone()[0]

        conv_turns = conn.execute(
            "SELECT COUNT(*) FROM conversations c "
            "JOIN sequences s ON s.id = c.sequence_id WHERE s.brand_id = ?",
            (brand_id,),
        ).fetchone()[0]

        # by event type
        event_rows = conn.execute(
            "SELECT intent_event, COUNT(*) as cnt FROM sequences WHERE brand_id = ? GROUP BY intent_event",
            (brand_id,),
        ).fetchall()
        by_event = {r["intent_event"]: r["cnt"] for r in event_rows}

        # sequences per day (last 14 days)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=13)).date().isoformat()
        day_rows = conn.execute(
            "SELECT DATE(created_at) as day, COUNT(*) as cnt "
            "FROM sequences WHERE brand_id = ? AND DATE(created_at) >= ? "
            "GROUP BY day ORDER BY day",
            (brand_id, cutoff),
        ).fetchall()
        by_day = [{"date": r["day"], "count": r["cnt"]} for r in day_rows]

        # step delivery with channel info
        step_rows = conn.execute(
            "SELECT m.step, m.channel, COUNT(*) as total, "
            "SUM(CASE WHEN m.send_status IN ('sent','stubbed') THEN 1 ELSE 0 END) as success "
            "FROM messages_sent m "
            "JOIN sequences s ON s.id = m.sequence_id "
            "WHERE s.brand_id = ? "
            "GROUP BY m.step, m.channel ORDER BY m.step",
            (brand_id,),
        ).fetchall()
        steps = [
            {
                "step": r["step"],
                "channel": r["channel"] or "whatsapp",
                "sent": r["total"],
                "success": r["success"],
            }
            for r in step_rows
        ]

        # recent sequences (last 20)
        recent_rows = conn.execute(
            "SELECT id, name, phone, intent_event, status, intent_json, "
            "variant, attribution_step, created_at "
            "FROM sequences WHERE brand_id = ? ORDER BY id DESC LIMIT 20",
            (brand_id,),
        ).fetchall()
        recent = []
        for r in recent_rows:
            intent = json.loads(r["intent_json"]) if r["intent_json"] else {}
            recent.append({
                "id":               r["id"],
                "name":             r["name"] or "—",
                "phone":            r["phone"] or "—",
                "event":            r["intent_event"],
                "status":           r["status"],
                "variant":          r["variant"] or "control",
                "attribution_step": r["attribution_step"],
                "cart_value":       intent.get("cart_value") or 0,
                "currency":         intent.get("currency") or "INR",
                "created_at":       r["created_at"][:19].replace("T", " "),
            })

        # A/B variant performance
        ab_rows = conn.execute(
            "SELECT variant, COUNT(*) as total, "
            "SUM(CASE WHEN status = 'suppressed' THEN 1 ELSE 0 END) as recovered "
            "FROM sequences WHERE brand_id = ? AND variant IS NOT NULL "
            "GROUP BY variant",
            (brand_id,),
        ).fetchall()
        ab_results = [
            {
                "variant":       r["variant"],
                "total":         r["total"],
                "recovered":     r["recovered"],
                "recovery_rate": round(r["recovered"] / r["total"] * 100, 1) if r["total"] else 0.0,
            }
            for r in ab_rows
        ]

        # Attribution — which step converted
        attr_rows = conn.execute(
            "SELECT attribution_step, COUNT(*) as cnt "
            "FROM sequences WHERE brand_id = ? AND status = 'suppressed' "
            "AND attribution_step IS NOT NULL "
            "GROUP BY attribution_step ORDER BY attribution_step",
            (brand_id,),
        ).fetchall()
        attribution = [{"step": r["attribution_step"], "count": r["cnt"]} for r in attr_rows]

        # Retry queue summary
        retry_summary = _get_retry_summary()

        # Objection intelligence
        objection_data = _get_objection_insights(brand_id, conn)

        return {
            "brand_id": brand_id,
            "totals": {
                "total":              total,
                "active":             active,
                "suppressed":         suppressed,
                "in_conversation":    in_conversation,
                "handed_off":         handed_off,
                "opt_outs":           opt_outs,
                "conv_turns":         conv_turns,
                "recovery_rate_pct":  recovery_rate,
                "recovered_revenue":  round(recovered_revenue, 2),
            },
            "by_event":      by_event,
            "by_day":        by_day,
            "steps":         steps,
            "recent":        recent,
            "ab_results":    ab_results,
            "attribution":   attribution,
            "retry_queue":   retry_summary,
            "objections":    objection_data,
        }
    finally:
        conn.close()


def _get_retry_summary() -> dict:
    try:
        conn = _conn()
        pending   = conn.execute("SELECT COUNT(*) FROM retry_queue WHERE status='pending'").fetchone()[0]
        dead      = conn.execute("SELECT COUNT(*) FROM retry_queue WHERE status='dead'").fetchone()[0]
        succeeded = conn.execute("SELECT COUNT(*) FROM retry_queue WHERE status='succeeded'").fetchone()[0]
        conn.close()
        return {"pending": pending, "dead": dead, "succeeded": succeeded}
    except Exception:
        return {"pending": 0, "dead": 0, "succeeded": 0}


def _get_objection_insights(brand_id: str, conn) -> list[dict]:  # brand_id kept for internal query
    """Mine customer conversation messages for common objection themes."""
    try:
        rows = conn.execute(
            "SELECT c.message FROM conversations c "
            "JOIN sequences s ON s.id = c.sequence_id "
            "WHERE s.brand_id = ? AND c.role = 'customer'",
            (brand_id,),
        ).fetchall()
    except Exception:
        return []

    counts: dict[str, int] = {k: 0 for k in _OBJECTION_PATTERNS}
    total_messages = len(rows)

    for row in rows:
        msg_lower = row["message"].lower()
        for category, keywords in _OBJECTION_PATTERNS.items():
            if any(kw in msg_lower for kw in keywords):
                counts[category] += 1

    results = [
        {
            "category": cat,
            "count":    cnt,
            "pct":      round(cnt / total_messages * 100, 1) if total_messages else 0.0,
        }
        for cat, cnt in sorted(counts.items(), key=lambda x: -x[1])
        if cnt > 0
    ]
    return results


def get_sequences_for_export() -> list[dict]:
    from app.config import settings
    brand_id = settings.brand_id
    if not DB_PATH.exists():
        return []
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT id, name, phone, intent_event, status, intent_json, "
            "variant, attribution_step, created_at "
            "FROM sequences WHERE brand_id = ? ORDER BY id DESC",
            (brand_id,),
        ).fetchall()
        result = []
        for r in rows:
            intent = json.loads(r["intent_json"]) if r["intent_json"] else {}
            result.append({
                "id":               r["id"],
                "name":             r["name"] or "",
                "phone":            r["phone"] or "",
                "event":            r["intent_event"],
                "status":           r["status"],
                "variant":          r["variant"] or "control",
                "attribution_step": r["attribution_step"],
                "cart_value":       intent.get("cart_value") or 0,
                "currency":         intent.get("currency") or "INR",
                "created_at":       r["created_at"][:19].replace("T", " "),
            })
        return result
    finally:
        conn.close()


def _empty() -> dict:
    return {
        "brand_id": "",
        "totals": {
            "total": 0, "active": 0, "suppressed": 0,
            "in_conversation": 0, "handed_off": 0,
            "opt_outs": 0, "conv_turns": 0,
            "recovery_rate_pct": 0.0, "recovered_revenue": 0,
        },
        "by_event":    {},
        "by_day":      [],
        "steps":       [],
        "recent":      [],
        "ab_results":  [],
        "attribution": [],
        "retry_queue": {"pending": 0, "dead": 0, "succeeded": 0},
        "objections":  [],
    }
