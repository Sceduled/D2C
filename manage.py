#!/usr/bin/env python3
"""
D2C Agent — Management CLI

Usage:
  python manage.py sequences list [--brand BRAND_ID] [--status STATUS]
  python manage.py sequences show --id SEQ_ID
  python manage.py retry-queue list
  python manage.py retry-queue flush
  python manage.py analytics --brand BRAND_ID [--export]
  python manage.py objections --brand BRAND_ID
  python manage.py health-check
  python manage.py validate --brand BRAND_ID
  python manage.py replay --sequence SEQ_ID [--limit N]
  python manage.py blacklist list
  python manage.py blacklist remove --phone PHONE

All operations are read-only except: retry-queue flush, blacklist remove.
Requires the app's .env to be present in the current directory.
"""

import argparse
import json
import os
import sys
from pathlib import Path

# Ensure project root is on the path so app.* imports work
sys.path.insert(0, str(Path(__file__).parent))

from dotenv import load_dotenv
load_dotenv()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _print_table(headers: list[str], rows: list[list]) -> None:
    widths = [max(len(str(h)), max((len(str(r[i])) for r in rows), default=0))
              for i, h in enumerate(headers)]
    sep = "  ".join("-" * w for w in widths)
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    print(fmt.format(*headers))
    print(sep)
    for row in rows:
        print(fmt.format(*[str(c) for c in row]))


def _db_conn():
    import sqlite3
    from app.db import DB_PATH
    if not DB_PATH.exists():
        print(f"[error] Database not found at {DB_PATH}")
        print("        Run the server or demo.py first to initialise the database.")
        sys.exit(1)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


# ---------------------------------------------------------------------------
# sequences list
# ---------------------------------------------------------------------------

def cmd_sequences_list(args):
    conn = _db_conn()
    query = "SELECT id, brand_id, name, phone, intent_event, status, variant, attribution_step, created_at FROM sequences WHERE 1=1"
    params = []
    if args.brand:
        query += " AND brand_id = ?"
        params.append(args.brand)
    if args.status:
        query += " AND status = ?"
        params.append(args.status)
    query += " ORDER BY id DESC LIMIT 50"
    rows = conn.execute(query, params).fetchall()
    conn.close()
    if not rows:
        print("No sequences found.")
        return
    _print_table(
        ["ID", "Brand", "Name", "Phone", "Event", "Status", "Variant", "ConvStep", "Created"],
        [[r["id"], r["brand_id"], r["name"] or "—", r["phone"] or "—",
          r["intent_event"], r["status"], r["variant"] or "control",
          r["attribution_step"] or "—", r["created_at"][:16]] for r in rows],
    )
    print(f"\n{len(rows)} sequence(s) shown (max 50)")


# ---------------------------------------------------------------------------
# sequences show
# ---------------------------------------------------------------------------

def cmd_sequences_show(args):
    conn = _db_conn()
    row = conn.execute("SELECT * FROM sequences WHERE id = ?", (args.id,)).fetchone()
    if not row:
        print(f"Sequence {args.id} not found.")
        conn.close()
        return

    print(f"\n── Sequence #{row['id']} ──────────────────────")
    for key in row.keys():
        val = row[key]
        if key == "intent_json" and val:
            print(f"  {key}:")
            intent = json.loads(val)
            for k, v in intent.items():
                print(f"    {k}: {v}")
        else:
            print(f"  {key}: {val}")

    msgs = conn.execute(
        "SELECT step, channel, send_status, sent_at FROM messages_sent WHERE sequence_id = ? ORDER BY id",
        (args.id,),
    ).fetchall()
    if msgs:
        print(f"\n── Messages sent ({len(msgs)}) ──")
        _print_table(
            ["Step", "Channel", "Status", "Sent At"],
            [[m["step"], m["channel"], m["send_status"], m["sent_at"][:16]] for m in msgs],
        )

    convs = conn.execute(
        "SELECT role, message, created_at FROM conversations WHERE sequence_id = ? ORDER BY id",
        (args.id,),
    ).fetchall()
    if convs:
        print(f"\n── Conversation ({len(convs)} turns) ──")
        for c in convs:
            label = "Customer" if c["role"] == "customer" else "  Agent "
            print(f"  [{c['created_at'][:16]}] {label}: {c['message'][:120]}")

    conn.close()


# ---------------------------------------------------------------------------
# retry-queue list
# ---------------------------------------------------------------------------

def cmd_retry_list(args):
    conn = _db_conn()
    rows = conn.execute(
        "SELECT id, sequence_id, step, channel, phone, attempts, status, next_retry_at, created_at "
        "FROM retry_queue ORDER BY id DESC LIMIT 50"
    ).fetchall()
    conn.close()
    if not rows:
        print("Retry queue is empty.")
        return
    _print_table(
        ["ID", "SeqID", "Step", "Ch", "Phone", "Attempts", "Status", "NextRetry"],
        [[r["id"], r["sequence_id"], r["step"], r["channel"],
          r["phone"], r["attempts"], r["status"], r["next_retry_at"][:16]] for r in rows],
    )


# ---------------------------------------------------------------------------
# retry-queue flush (re-queue all dead items as pending)
# ---------------------------------------------------------------------------

def cmd_retry_flush(args):
    conn = _db_conn()
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    cur = conn.execute(
        "UPDATE retry_queue SET status='pending', attempts=0, next_retry_at=? WHERE status='dead'",
        (now,),
    )
    conn.commit()
    conn.close()
    print(f"Flushed {cur.rowcount} dead item(s) back to pending. They will retry on the next processor cycle (≤5 min).")


# ---------------------------------------------------------------------------
# analytics
# ---------------------------------------------------------------------------

def cmd_analytics(args):
    from app.dashboard import get_metrics
    data = get_metrics(args.brand)

    t = data["totals"]
    print(f"\n── Analytics: {args.brand} ──────────────────")
    print(f"  Total sequences:    {t['total']}")
    print(f"  Active:             {t['active']}")
    print(f"  Recovered:          {t['suppressed']} ({t['recovery_rate_pct']}%)")
    print(f"  Revenue recovered:  {t['recovered_revenue']}")
    print(f"  In conversation:    {t['in_conversation']}")
    print(f"  Handed off:         {t['handed_off']}")
    print(f"  Opt-outs:           {t['opt_outs']}")
    print(f"  Conversation turns: {t['conv_turns']}")

    if data.get("ab_results"):
        print(f"\n── A/B Test Results ──")
        _print_table(
            ["Variant", "Total", "Recovered", "Rate%"],
            [[r["variant"], r["total"], r["recovered"], r["recovery_rate"]]
             for r in data["ab_results"]],
        )

    if data.get("attribution"):
        print(f"\n── Attribution (which step converted) ──")
        _print_table(
            ["Step", "Conversions"],
            [[r["step"], r["count"]] for r in data["attribution"]],
        )

    rq = data.get("retry_queue", {})
    print(f"\n── Retry Queue ──")
    print(f"  Pending:   {rq.get('pending', 0)}")
    print(f"  Succeeded: {rq.get('succeeded', 0)}")
    print(f"  Dead:      {rq.get('dead', 0)}")

    if args.export:
        from app.dashboard import get_sequences_for_export
        import csv, io
        rows = get_sequences_for_export(args.brand)
        path = Path(f"{args.brand}_export.csv")
        with open(path, "w", newline="", encoding="utf-8") as f:
            if rows:
                writer = csv.DictWriter(f, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
        print(f"\nExported {len(rows)} rows → {path}")


# ---------------------------------------------------------------------------
# objections
# ---------------------------------------------------------------------------

def cmd_objections(args):
    from app.dashboard import _get_objection_insights, _conn as _dash_conn
    conn = _dash_conn()
    insights = _get_objection_insights(args.brand, conn)
    conn.close()
    if not insights:
        print("No conversation data yet for objection analysis.")
        return
    print(f"\n── Objection Intelligence: {args.brand} ──")
    _print_table(
        ["Category", "Count", "% of Messages"],
        [[r["category"], r["count"], f"{r['pct']}%"] for r in insights],
    )


# ---------------------------------------------------------------------------
# health-check
# ---------------------------------------------------------------------------

def cmd_health_check(args):
    import httpx
    from app.config import settings
    from app.db import DB_PATH, get_retry_queue_summary

    print("\n── D2C Agent Health Check ──────────────────")

    checks = {}

    # SQLite
    if DB_PATH.exists():
        checks["SQLite"] = ("ok", str(DB_PATH))
    else:
        checks["SQLite"] = ("MISSING", str(DB_PATH))

    # Groq
    try:
        from groq import Groq
        Groq(api_key=settings.groq_api_key).models.list()
        checks["Groq API"] = ("ok", "connected")
    except Exception as e:
        checks["Groq API"] = ("FAIL", str(e)[:60])

    # AiSensy
    try:
        r = httpx.get("https://apis.aisensy.com/", timeout=5)
        checks["AiSensy"] = ("ok" if r.status_code < 500 else "WARN", f"HTTP {r.status_code}")
    except Exception as e:
        checks["AiSensy"] = ("FAIL", str(e)[:60])

    # Bolna AI
    try:
        r = httpx.get("https://api.bolna.ai/", timeout=5)
        checks["Bolna AI"] = ("ok" if r.status_code < 500 else "WARN", f"HTTP {r.status_code}")
    except Exception as e:
        checks["Bolna AI"] = ("FAIL", str(e)[:60])

    # SendGrid
    if settings.sendgrid_api_key:
        try:
            r = httpx.get(
                "https://api.sendgrid.com/v3/scopes",
                headers={"Authorization": f"Bearer {settings.sendgrid_api_key}"},
                timeout=5,
            )
            checks["SendGrid"] = ("ok" if r.status_code == 200 else "WARN", f"HTTP {r.status_code}")
        except Exception as e:
            checks["SendGrid"] = ("FAIL", str(e)[:60])

    for service, (status, detail) in checks.items():
        icon = "✓" if status == "ok" else ("⚠" if status == "WARN" else "✗")
        print(f"  {icon}  {service:<12} {status:<8}  {detail}")

    # Retry queue
    if DB_PATH.exists():
        rq = get_retry_queue_summary()
        print(f"\n  Retry queue — pending: {rq['pending']} | dead: {rq['dead']} | succeeded: {rq['succeeded']}")
        if rq["dead"] > 0:
            print(f"  ⚠  {rq['dead']} dead item(s) in retry queue. Run: python manage.py retry-queue flush")

    print()


# ---------------------------------------------------------------------------
# validate brand config
# ---------------------------------------------------------------------------

def cmd_validate(args):
    from app.brand_loader import load_brand
    print(f"\n── Validating brand: {args.brand} ──")
    try:
        brand = load_brand(args.brand)
    except Exception as e:
        print(f"  ✗ Failed to load brand config: {e}")
        return

    required_keys = ["brand_name", "brand_voice", "product_logic", "checkout_url",
                     "api_key", "timezone", "send_window_start", "send_window_end"]
    optional_keys = ["language", "voice_enabled", "email_fallback_enabled",
                     "max_messages_per_day", "max_conversation_turns",
                     "human_handoff_email", "replenishment_delay_days",
                     "ab_test", "crm"]

    all_ok = True
    for key in required_keys:
        if brand.get(key):
            print(f"  ✓ {key}")
        else:
            print(f"  ✗ {key} — MISSING or empty")
            all_ok = False

    print()
    for key in optional_keys:
        val = brand.get(key)
        status = "✓" if val else "—"
        print(f"  {status} {key}: {val}")

    # CRM check
    crm = brand.get("crm", {})
    provider = crm.get("provider")
    print(f"\n  CRM provider: {provider or 'disabled'}")

    if all_ok:
        print(f"\n  Brand config looks good.")
    else:
        print(f"\n  ⚠  Fix the missing required fields above before going live.")


# ---------------------------------------------------------------------------
# replay — test current AI prompt against historical conversations
# ---------------------------------------------------------------------------

def cmd_replay(args):
    from app.db import get_sequence, get_conversation_history
    from app.brand_loader import load_brand
    from app.conversation_agent import generate_reply

    seq = get_sequence(args.sequence)
    if not seq:
        print(f"Sequence {args.sequence} not found.")
        return

    brand = load_brand(seq["brand_id"])
    intent = json.loads(seq["intent_json"])
    customer_name = intent.get("customer_name")
    history = get_conversation_history(args.sequence, limit=50)

    if not history:
        print("No conversation history for this sequence.")
        return

    limit = args.limit or len(history)
    customer_turns = [t for t in history if t["role"] == "customer"][:limit]

    print(f"\n── Replay: Sequence #{args.sequence} | Brand: {seq['brand_id']} ──")
    print(f"   Customer: {customer_name or 'unknown'} | {len(history)} total turns")
    print(f"   Replaying {len(customer_turns)} customer message(s) through current AI prompt\n")

    context: list[dict] = []
    for i, turn in enumerate(customer_turns):
        msg = turn["message"]
        print(f"── Turn {i+1} ──────────────────────────────")
        print(f"  Customer: {msg}")

        new_reply = generate_reply(msg, context, brand, customer_name)
        print(f"  New AI:   {new_reply}")

        # Find the original stored reply (next assistant turn after this customer turn)
        full_idx = next(
            (j for j, t in enumerate(history) if t["role"] == "customer" and t["message"] == msg),
            None,
        )
        if full_idx is not None and full_idx + 1 < len(history):
            orig = history[full_idx + 1]
            if orig["role"] == "assistant":
                print(f"  Old AI:   {orig['message']}")

        context.append({"role": "customer", "message": msg})
        context.append({"role": "assistant", "message": new_reply})
        print()


# ---------------------------------------------------------------------------
# blacklist
# ---------------------------------------------------------------------------

def cmd_blacklist_list(args):
    conn = _db_conn()
    rows = conn.execute(
        "SELECT phone, reason, created_at FROM blacklist ORDER BY created_at DESC"
    ).fetchall()
    conn.close()
    if not rows:
        print("Blacklist is empty.")
        return
    _print_table(
        ["Phone", "Reason", "Added"],
        [[r["phone"], r["reason"], r["created_at"][:16]] for r in rows],
    )


def cmd_blacklist_remove(args):
    conn = _db_conn()
    cur = conn.execute("DELETE FROM blacklist WHERE phone = ?", (args.phone,))
    conn.commit()
    conn.close()
    if cur.rowcount:
        print(f"Removed {args.phone} from blacklist.")
    else:
        print(f"{args.phone} was not in the blacklist.")


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        prog="manage.py",
        description="D2C Agent — Management CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # sequences
    seq_p = sub.add_parser("sequences", help="Manage sequences")
    seq_sub = seq_p.add_subparsers(dest="subcommand", required=True)

    seq_list = seq_sub.add_parser("list", help="List sequences")
    seq_list.add_argument("--brand", default=None)
    seq_list.add_argument("--status", default=None,
                          choices=["active", "suppressed", "in_conversation", "handed_off"])

    seq_show = seq_sub.add_parser("show", help="Show sequence detail + conversation")
    seq_show.add_argument("--id", type=int, required=True)

    # retry-queue
    rq_p = sub.add_parser("retry-queue", help="Manage retry queue")
    rq_sub = rq_p.add_subparsers(dest="subcommand", required=True)
    rq_sub.add_parser("list", help="List retry queue items")
    rq_sub.add_parser("flush", help="Re-queue all dead items as pending")

    # analytics
    ana_p = sub.add_parser("analytics", help="View analytics")
    ana_p.add_argument("--brand", required=True)
    ana_p.add_argument("--export", action="store_true", help="Export to CSV")

    # objections
    obj_p = sub.add_parser("objections", help="Objection intelligence report")
    obj_p.add_argument("--brand", required=True)

    # health-check
    sub.add_parser("health-check", help="Check all integration statuses")

    # validate
    val_p = sub.add_parser("validate", help="Validate brand config")
    val_p.add_argument("--brand", required=True)

    # replay
    rep_p = sub.add_parser("replay", help="Replay historical conversation through current AI")
    rep_p.add_argument("--sequence", type=int, required=True)
    rep_p.add_argument("--limit", type=int, default=None,
                       help="Max customer turns to replay (default: all)")

    # blacklist
    bl_p = sub.add_parser("blacklist", help="Manage opt-out blacklist")
    bl_sub = bl_p.add_subparsers(dest="subcommand", required=True)
    bl_sub.add_parser("list", help="List blacklisted phones")
    bl_remove = bl_sub.add_parser("remove", help="Remove phone from blacklist")
    bl_remove.add_argument("--phone", required=True)

    args = parser.parse_args()

    dispatch = {
        ("sequences",    "list"):    cmd_sequences_list,
        ("sequences",    "show"):    cmd_sequences_show,
        ("retry-queue",  "list"):    cmd_retry_list,
        ("retry-queue",  "flush"):   cmd_retry_flush,
        ("analytics",    None):      cmd_analytics,
        ("objections",   None):      cmd_objections,
        ("health-check", None):      cmd_health_check,
        ("validate",     None):      cmd_validate,
        ("replay",       None):      cmd_replay,
        ("blacklist",    "list"):    cmd_blacklist_list,
        ("blacklist",    "remove"):  cmd_blacklist_remove,
    }

    key = (args.command, getattr(args, "subcommand", None))
    fn = dispatch.get(key)
    if fn:
        fn(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
