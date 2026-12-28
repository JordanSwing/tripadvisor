#!/usr/bin/env python3
"""Intent routing evaluation harness for evals/intent_cases.jsonl."""
from __future__ import annotations
import argparse, json, os, sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))


def normalize_value(v):
    if isinstance(v, dict):
        if v.get("code"): return normalize_value(v["code"])
        if "label" in v and len(v) <= 3 and "type" in v: return normalize_value(v["label"])
        if "name" in v: return normalize_value(v["name"])
        return {k: normalize_value(x) for k, x in v.items() if x is not None}
    if isinstance(v, list): return [normalize_value(x) for x in v]
    if isinstance(v, str):
        s = v.strip()
        if len(s) >= 10 and s[4:5] == "-" and s[7:8] == "-": return s[:10]
        if s[:1].isupper(): return s.lower()
    return v


def slot_matches(expected, got):
    e, g = normalize_value(expected), normalize_value(got)
    if isinstance(e, dict) and isinstance(g, dict):
        return all(slot_matches(v, g.get(k)) for k, v in e.items())
    if isinstance(e, list) and isinstance(g, list):
        return all(any(slot_matches(x, y) for y in g) for x in e)
    if isinstance(e, str) and isinstance(g, str):
        if e.lower() in g or g in e: return True
        # time comparison "17:00" vs "2025-06-15T17:00:00"
        if e.isdigit() or ":" in e: return e in g
        return e == g
    return e == g


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", default=str(ROOT / "evals" / "intent_cases.jsonl"))
    ap.add_argument("--live", action="store_true", help="use DeepSeek NLU (requires DEEPSEEK_API_KEY)")
    ap.add_argument("--min-intent-match", type=float, default=0.90)
    ap.add_argument("--min-slot-accuracy", type=float, default=0.85)
    ap.add_argument("--enforce", action="store_true", help="exit non-zero when below thresholds")
    ap.add_argument("--report", default=str(ROOT / "evals" / "reports" / "last.json"))
    args = ap.parse_args()
    if args.live:
        if not os.environ.get("DEEPSEEK_API_KEY"):
            print("ERROR: --live requires DEEPSEEK_API_KEY"); sys.exit(2)
        os.environ["LLM_MODE"] = "live"
    else:
        os.environ["LLM_MODE"] = "mock"
    os.environ.setdefault("EXPEDIA_MODE", "mock")
    from app.nlu import route_and_extract
    rows = [json.loads(l) for l in open(args.cases, encoding="utf-8") if l.strip()]
    base_ctx = {"shared": {"start_date": {"value": "2025-06-15"}, "end_date": {"value": "2025-06-20"}},
                "hotel": {}, "flight": {}, "transfer": {}, "car_rental": {}, "activities": {}, "itinerary": {}}
    intent_tp = defaultdict(int); intent_fp = defaultdict(int); intent_fn = defaultdict(int)
    exact = 0; slot_total = 0; slot_ok = 0; misses = []
    for r in rows:
        got = route_and_extract(r["utterance"], base_ctx)
        gi = set(got.get("intents") or [])
        ei = set(r.get("expected_intents") or [])
        for x in gi & ei: intent_tp[x] += 1
        for x in gi - ei: intent_fp[x] += 1
        for x in ei - gi: intent_fn[x] += 1
        if gi == ei: exact += 1
        else: misses.append({"id": r["id"], "utterance": r["utterance"], "expected_intents": sorted(ei), "got_intents": sorted(gi), "type": "intent"})
        gs = got.get("slots") or {}
        for path, exp in (r.get("expected_slots") or {}).items():
            slot_total += 1
            got_val = gs.get(path)
            if got_val is None and path.startswith("shared.party."):
                sub = path.split(".")[2]
                party = gs.get("shared.party")
                if isinstance(party, dict): got_val = party.get(sub)
            if got_val is None:
                misses.append({"id": r["id"], "path": path, "expected": exp, "got": None, "type": "slot"})
                continue
            if slot_matches(exp, got_val): slot_ok += 1
            else: misses.append({"id": r["id"], "path": path, "expected": exp, "got": got_val, "type": "slot"})
    total = len(rows)
    metrics = {
        "mode": "live" if args.live else "mock",
        "cases": total,
        "intent_exact_match": round(exact / max(1, total), 4),
        "slot_accuracy": round(slot_ok / max(1, slot_total), 4) if slot_total else None,
        "slot_assertions": slot_total,
        "per_intent": {k: {"precision": round(intent_tp[k] / max(1, intent_tp[k] + intent_fp[k]), 3),
                            "recall": round(intent_tp[k] / max(1, intent_tp[k] + intent_fn[k]), 3),
                            "f1": round(2 * intent_tp[k] / max(1, 2 * intent_tp[k] + intent_fp[k] + intent_fn[k]), 3)}
                       for k in sorted(set(intent_tp) | set(intent_fp) | set(intent_fn))},
        "misses": misses,
    }
    report_path = Path(args.report); report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(f"mode={metrics['mode']} cases={total} intent_exact={metrics['intent_exact_match']:.1%} slot_accuracy={metrics['slot_accuracy']:.1%} assertions={slot_total} misses_intent={sum(1 for m in misses if m['type']=='intent')}")
    if args.live:
        ok = metrics["intent_exact_match"] >= args.min_intent_match and (metrics["slot_accuracy"] or 0) >= args.min_slot_accuracy
        print("thresholds:", "PASS" if ok else "FAIL")
        if args.enforce and not ok: sys.exit(1)
    else:
        print("note: mock stub score is an offline harness calibration, not DeepSeek model quality")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
