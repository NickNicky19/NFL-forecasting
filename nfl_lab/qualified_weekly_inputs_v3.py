"""Qualified weekly input/query/export adapters for A's existing producer.

No network, model load, fit, scheduler, selector or grader runs on import.
Native source qualification and trusted inference remain with the registered
backend. This layer preserves original values/clocks and records every cell.
"""
from __future__ import annotations
import hashlib
import json
import math
from datetime import datetime, timezone

VERSION = "A-QUALIFIED-WEEKLY-INPUTS-v3"
TARGETS = ("pass_yd","pass_td","pass_cmp","pass_att","pass_int","rush_yd",
           "rush_att","rec","rec_yd","rush_rec_yd","anytime_td","nick-chart-ppr-v1")
FAILURES = {"MISSING_SOURCE","STALE_INPUT","MODEL_UNAVAILABLE","ALLOCATION",
            "FAILED_RUN","LATE_DELIVERY","UNSUPPORTED_PRODUCT","CONTRACT_MISMATCH"}

def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(",",":"),
                       allow_nan=False) + "\n").encode()

def commitment(value):
    return hashlib.sha256(canonical(value)).hexdigest()

def instant(value):
    parsed = datetime.fromisoformat(str(value).replace("Z","+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Timezone-aware clock required")
    return parsed.astimezone(timezone.utc)

def require(ok, message):
    if not ok:
        raise ValueError(message)

def validate_roster(roster):
    require(roster["schema_version"] == VERSION + "-roster", "Roster version")
    cells = roster["categories"]
    require(set(cells) == set(TARGETS), "All twelve category contracts required")
    seen = set()
    for category, cell in cells.items():
        primary = cell["primary"]
        if primary is None:
            require(cell["unavailable_reason"], "Unsupported cell needs a reason")
            require(not cell["challengers"], "No invented unsupported challenger")
            continue
        require(primary["designation"] == "PRIMARY", "Explicit primary required")
        require(all(s["designation"] == "CHALLENGER" for s in cell["challengers"]),
                "Challengers cannot be additional primaries")
        for slot in [primary, *cell["challengers"]]:
            require(slot["category"] == category and slot["id"] not in seen,
                    "Unique exact category/product slot required")
            seen.add(slot["id"])
            require(slot["designation"] in {"PRIMARY","CHALLENGER"}, "Designation")
            require(slot["model_sha256"] and slot["procedure_version"]
                    and slot["feature_order_sha256"] and slot["source_contract"],
                    "Exact model, procedure, feature and source bindings required")
            require(slot["update_rule"] == "STATIC_FIT_REUSE_IF_CONTRACT_COMPATIBLE",
                    "No implicit rolling refit")
    return roster

def admit_sources(receipts, bodies, *, source_contract, information_cutoff_utc,
                  actual_now_utc, required_names, input_version):
    """Bodies must be supplied by the original permitted source adapter."""
    cutoff, now = instant(information_cutoff_utc), instant(actual_now_utc)
    require(cutoff <= now, "Actual information cutoff cannot be future")
    require(set(required_names) <= set(receipts), "MISSING_SOURCE")
    used = {}
    for name in required_names:
        receipt = receipts[name]
        require(receipt["use"] == "FORECAST_FEATURE_INPUT",
                "Grading-only corrections are not feature inputs")
        require(receipt["source_contract"] == source_contract, "CONTRACT_MISMATCH")
        observed = instant(receipt["observed_utc"])
        require(observed <= cutoff, "Source observed after information cutoff")
        age = (now - observed).total_seconds()
        require(0 <= age <= receipt["maximum_age_seconds"], "STALE_INPUT")
        body = bodies[name]
        require(type(body) is bytes and len(body) == receipt["bytes"]
                and hashlib.sha256(body).hexdigest() == receipt["sha256"],
                "Reopenable exact source body required")
        used[name] = dict(receipt)
    return {"source_contract":source_contract, "receipts":used,
            "information_cutoff_utc":cutoff.isoformat(),
            "source_packet_sha256":commitment(used), "input_version":input_version}

def query_adapter(native_rows, *, season, week, information_cutoff_utc,
                  actual_now_utc, query_source_sha256):
    """Accept exact queries from the pinned current-roster/schedule builder.

    No name matching, roster-backfill, outcome-based eligibility or zero fill.
    """
    now, cutoff = instant(actual_now_utc), instant(information_cutoff_utc)
    require(cutoff <= now, "Actual information cutoff cannot be future")
    seen, accepted, excluded = set(), [], []
    for original in native_rows:
        allowed = ("season","week","game_id","player_id","team","opponent",
                   "position","kickoff_utc","roster_observed_utc","identity_status")
        row = {key: original.get(key) for key in allowed}
        reason = None
        key = (row.get("game_id"), row.get("player_id"))
        if row.get("season") != season or row.get("week") != week:
            reason = "WRONG_SEASON_WEEK"
        elif not all(row.get(k) for k in ("game_id","player_id","team","opponent",
                                          "position","kickoff_utc")):
            reason = "IDENTITY_UNAVAILABLE"
        elif key in seen:
            reason = "DUPLICATE_IDENTITY"
        elif row["identity_status"] != "SOURCE_EXACT":
            reason = "IDENTITY_UNQUALIFIED"
        else:
            try:
                if instant(row["kickoff_utc"]) <= now:
                    reason = "ELAPSED_GAME"
                elif instant(row["roster_observed_utc"]) > cutoff:
                    reason = "ROSTER_OBSERVED_AFTER_CUTOFF"
            except (ValueError, TypeError):
                reason = "CLOCK_UNAVAILABLE"
        if reason:
            excluded.append({"query":row,"reason":reason})
            continue
        seen.add(key)
        # ACT/INA or a missing stat cannot prove participation.
        row["participation_state"] = "unknown"
        row["query_source_sha256"] = query_source_sha256
        accepted.append(row)
    # Quarantine every copy of a duplicate, including the initially seen one.
    duplicates = {(r["query"].get("game_id"),r["query"].get("player_id"))
                  for r in excluded if r["reason"] == "DUPLICATE_IDENTITY"}
    kept = []
    for row in accepted:
        if (row["game_id"],row["player_id"]) in duplicates:
            excluded.append({"query":row,"reason":"DUPLICATE_IDENTITY"})
        else:
            kept.append(row)
    return {"rows":kept,"excluded":excluded,
            "query_commitment":commitment(kept)}

def expected_cases(roster, queries):
    validate_roster(roster)
    result = []
    for category in TARGETS:
        cell = roster["categories"][category]
        if cell["primary"] is None:
            continue
        for slot in [cell["primary"], *cell["challengers"]]:
            for q in queries:
                if q["position"] not in slot["roles"]:
                    continue
                identity = {k:q[k] for k in ("season","week","game_id","player_id")}
                result.append({**identity,"category":category,"slot":slot["id"],
                    "designation":slot["designation"],
                    "case_id":commitment({**identity,"category":category,
                                          "slot":slot["id"]})})
    return result

def typed_forecast(slot, query, native, *, source_packet, registered_utc,
                   actual_now_utc):
    """Project a native result. Never recompute or relabel an old forecast."""
    require(native["model_sha256"] == slot["model_sha256"]
            and native["procedure_version"] == slot["procedure_version"],
            "Wrong native model/procedure")
    require(native["functional"] == slot["functional"], "Wrong forecast functional")
    require(native["feature_order_sha256"] == slot["feature_order_sha256"]
            and native["source_contract"] == slot["source_contract"],
            "Training/inference contract mismatch")
    require(source_packet["input_version"] == slot["input_version"], "Input successor requires explicit compatibility")
    require(source_packet["source_contract"] == slot["source_contract"],
            "Source profile differs from the trained product")
    require(native["source_packet_sha256"] == source_packet["source_packet_sha256"]
            and native["query_source_sha256"] == query["query_source_sha256"],
            "Native consumed source/query commitments differ")
    for key in ("season","week","game_id","player_id"):
        require(native[key] == query[key], "Batch/single query identity mismatch")
    issued = instant(native["issued_utc"])
    require(instant(registered_utc) <= issued <= instant(actual_now_utc),
            "Preserve actual issue clock; no stale reissuance")
    require(instant(source_packet["information_cutoff_utc"]) <= issued
            < instant(query["kickoff_utc"]), "Invalid source/issue/game chronology")
    maximum = native.get("feature_max_source_available_utc")
    if maximum is None:
        require(native.get("prior_only") is True,
                "Unknown warm feature clock cannot be accepted")
    else:
        require(instant(maximum) <= instant(source_packet["information_cutoff_utc"]),
                "Future feature information")
    require(native["training_cutoff_utc"] == slot["training_cutoff_utc"],
            "Static model is not a fresh rolling-origin fit")
    require(instant(native["training_cutoff_utc"]) <=
            instant(source_packet["information_cutoff_utc"]),
            "Training origin exceeds forecast information cutoff")
    value = native["value"]
    require(value is None or (type(value) in (int,float) and math.isfinite(value)),
            "Finite number or explicit unavailable; booleans are invalid")
    if value is None:
        require(native.get("unavailable_reason"), "Unavailable needs a reason")
    elif slot["functional"] == "binary_probability":
        require(0 <= value <= 1 and slot["category"] == "anytime_td",
                "Inherited event probability orientation/support required")
    elif slot["category"] in {"pass_td","pass_cmp","pass_att","pass_int",
                              "rush_att","rec"}:
        require(value >= 0, "Count functional cannot be negative")
    if slot["id"] == "pass_td__COUNT_A_MEAN":
        require(native["corrector_application_count"] == 1,
                "Exact Count A mean correction must occur once")
        require(native["value_field"] == "expected_mean",
                "No legacy point, median or all-NaN mean substitution")
    result = {k:query[k] for k in ("season","week","game_id","player_id",
                                  "team","opponent","position","kickoff_utc")}
    result.update(category=slot["category"],slot=slot["id"],
        designation=slot["designation"],functional=slot["functional"],value=value,
        model_sha256=slot["model_sha256"],
        procedure_version=slot["procedure_version"],
        input_version=slot["input_version"],source_contract=slot["source_contract"],
        query_source_sha256=query["query_source_sha256"],
        source_packet_sha256=source_packet["source_packet_sha256"],
        information_cutoff_utc=source_packet["information_cutoff_utc"],
        issued_utc=native["issued_utc"],expiry_utc=native["expiry_utc"],
        value_origin=native["value_origin"],
        fallback_reason=native.get("fallback_reason"),
        unavailable_reason=native.get("unavailable_reason"),
        conditioning=slot["conditioning"],target_contract=slot["target_contract"],
        research_state="SHADOW",
        offer=None,side=None,probability=None,EV=None)
    require(issued < instant(result["expiry_utc"]) <= instant(query["kickoff_utc"]),
            "Expiry must be genuine and bounded")
    if slot["functional"] == "binary_probability":
        result["probability"] = value
    return result

def bind_offer(row, offer, *, decision_utc, maximum_age_seconds):
    """Optional qualified real offer only; forecast-only is the default."""
    out = dict(row)
    if offer is None:
        return out
    now = instant(decision_utc)
    require(instant(row["issued_utc"]) <= now < instant(row["kickoff_utc"]),
            "Offer decision cannot precede its forecast or follow kickoff")
    for key in ("game_id","player_id","category","target_contract"):
        require(offer[key] == row[key], "Offer identity/contract mismatch")
    require(offer["qualified"] is True and offer["book"] and offer["period"],
            "Real venue/period/source qualification required")
    observed = instant(offer["observed_utc"])
    require(observed <= now and (now-observed).total_seconds() <= maximum_age_seconds
            and now < instant(row["expiry_utc"]), "Stale offer or forecast")
    require(type(offer["line"]) in (int,float) and math.isfinite(offer["line"]),
            "Real finite offered line required")
    require(row["functional"] != "binary_probability",
            "Anytime-TD event markets need their own exact offered-side adapter")
    out["offer"] = dict(offer)
    if row["value"] is not None:
        side = ("OVER" if row["value"] > offer["line"] else
                "UNDER" if row["value"] < offer["line"] else None)
        out["side"] = side if side in offer["offered_sides"] else None
    return out

def delivery_lane(row, receipt, common_policy):
    """A late pregame packet is shadow; expiry never erases original evidence."""
    require(receipt["body_sha256"] and receipt["proof_sha256"]
            and receipt["kind"] in {"GITHUB_SERVER","APPROVED_PRIVATE_NATIVE"},
            "Genuine immutable persistence receipt required")
    issued, persisted = instant(row["issued_utc"]), instant(receipt["persisted_utc"])
    kickoff = instant(row["kickoff_utc"])
    require(issued <= persisted, "Persistence cannot precede issue")
    if persisted >= kickoff:
        return "FAILED_LATE_DELIVERY"
    if persisted >= instant(row["expiry_utc"]):
        return "EXPIRED_BEFORE_DELIVERY_SHADOW"
    if common_policy is None:
        return "NATIVE_SHADOW_COMMON_ORIGIN_UNPINNED"
    if instant(row["information_cutoff_utc"]) > instant(common_policy["input_cutoff_utc"]):
        return "LATE_ORIGIN_SHADOW"
    if persisted > instant(common_policy["issuance_deadline_utc"]):
        return "LATE_ORIGIN_SHADOW"
    if common_policy["native_horizon_compatible"] is not True:
        return "NATIVE_SHADOW_INCOMPATIBLE_HORIZON"
    return "PRIMARY_COMMON_COMPARISON_ELIGIBLE_RESEARCH_SHADOW"

def prepare_packet(roster, rows, expected, *, cycle, source_packet_sha256):
    validate_roster(roster)
    keys = [(r["game_id"],r["player_id"],r["category"],r["slot"]) for r in rows]
    require(len(keys) == len(set(keys)), "Duplicate output identity")
    wanted = {(r["game_id"],r["player_id"],r["category"],r["slot"]) for r in expected}
    require(set(keys) <= wanted, "Unregistered output case")
    return {"schema_version":VERSION+"-forecast","cycle":cycle,
            "roster_sha256":commitment(roster),
            "source_packet_sha256":source_packet_sha256,
            "expected_sha256":commitment(expected),"rows":rows,
            "coverage":{"expected":len(wanted),"generated":len(keys),
                        "available":sum(r["value"] is not None for r in rows),
                        "not_generated":len(wanted-set(keys))},
            "not_generated":[r for r in expected if
              (r["game_id"],r["player_id"],r["category"],r["slot"]) not in set(keys)],
            "publication_status":"PREPARED_NOT_PERSISTED",
            "scoring":"Canonical C/Website grader; no local grader or selector"}

def finalize_packet(prepared, receipt, readback_body, *, common_policy=None):
    body = canonical(prepared)
    require(type(readback_body) is bytes and readback_body == body
            and hashlib.sha256(body).hexdigest() == receipt["body_sha256"],
            "Actual original forecast bytes must reopen unchanged")
    lanes = [delivery_lane(r,receipt,common_policy) for r in prepared["rows"]]
    return {"schema_version":VERSION+"-delivery",
            "forecast_body_sha256":receipt["body_sha256"],"receipt":dict(receipt),
            "lanes":lanes,"rows":len(prepared["rows"]),
            "grading_route":"Existing C/Website canonical grading and selector"}

def failure_receipt(roster, *, cycle, recorded_utc, reasons, expected=None):
    validate_roster(roster)
    require(reasons and set(reasons) <= FAILURES, "Explicit permitted failure reason")
    return {"schema_version":VERSION+"-failure","cycle":cycle,
        "recorded_utc":recorded_utc,"roster_sha256":commitment(roster),
        "attempt_kind":"PRE_EXECUTION_READINESS",
        "forecast_rows":0,"inference_attempts":0,"new_fits":0,
        "expected_universe":"UNAVAILABLE" if expected is None else "ENUMERATED",
        "expected_cases":None if expected is None else len(expected),
        "categories":{k:{"status":("UNSUPPORTED_PRODUCT" if
             roster["categories"][k]["primary"] is None else reasons[0]),
             "reason":(roster["categories"][k]["unavailable_reason"] if
             roster["categories"][k]["primary"] is None else list(reasons))}
             for k in TARGETS},
        "missing_is_not_loss_or_abstention":True}

def cycle_gate(approval, ledger, *, cycle, batch, roster_sha256, actual_now_utc):
    """Read existing authority/charges before side effects; never grant a quota.

    The existing single-writer outer controller owns the atomic lease, hard
    CPU/wall/RSS/storage/source enforcement and original attempt ledger.
    """
    require(approval["approved"] is True, "ALLOCATION")
    require(approval["roster_sha256"] == roster_sha256, "Unregistered roster")
    require(cycle in approval["cycles"] and batch in approval["cycles"][cycle],
            "Unregistered cycle/batch")
    require(instant(approval["start_utc"]) <= instant(actual_now_utc)
            < instant(approval["end_utc"]), "Allocation window closed")
    attempts = [r for r in ledger if r["cycle"] == cycle and r["batch"] == batch]
    if attempts:
        return "NO_OP_ORIGINAL_ATTEMPT_EXISTS"
    for resource, cap in approval["cumulative_caps"].items():
        used = sum(r.get("charges",{}).get(resource,0) for r in ledger)
        reserve = approval["completion_reserves"].get(resource,0)
        require(used + reserve < cap, "ALLOCATION_EXHAUSTED")
    return "READY_FOR_EXISTING_OUTER_CONTROLLER"

def produce_prepared_batch(roster, queries, source_packet, backend, *,
                           cycle, registered_utc, actual_now_utc, controller,
                           checkpoint, utc_now=None):
    """Bridge already-qualified sources to the original trusted backend.

    controller() must attest the active registered single-writer lease and
    hard budget controller immediately before each backend call. This module
    neither acquires credentials nor deserializes arbitrary model files.
    The original backend returns typed native results; no model fit is added.
    """
    validate_roster(roster)
    now = utc_now or (lambda: datetime.now(timezone.utc).isoformat())
    require(instant(source_packet["information_cutoff_utc"]) <=
            instant(actual_now_utc), "Future batch information cutoff")
    expected = expected_cases(roster, queries)
    rows, failures = [], []
    slots = {s["id"]:s for cell in roster["categories"].values()
             for s in ([cell["primary"],*cell["challengers"]])
             if s is not None}
    by_query = {(q["game_id"],q["player_id"]):q for q in queries}
    # Persist the expected universe before the first backend call. Failed
    # inference cannot retroactively redefine eligibility or selected coverage.
    initial = prepare_packet(roster,[],expected,cycle=cycle,
        source_packet_sha256=source_packet["source_packet_sha256"])
    initial["failed_cases"] = []
    checkpoint(initial)
    stop = None
    for case in expected:
        try:
            controller(case)  # hard outer controller owns actual enforcement
        except Exception as exc:
            stop = {"reason":"ALLOCATION_OR_LEASE_STOP",
                    "exception_type":type(exc).__name__}
            break
        slot = slots[case["slot"]]
        q = by_query[(case["game_id"],case["player_id"])]
        try:
            native = backend(slot, q, source_packet)
            rows.append(typed_forecast(slot,q,native,source_packet=source_packet,
                registered_utc=registered_utc,actual_now_utc=now()))
        except Exception as exc:
            # Keep failed cases in the coverage receipt. Never forge zero,
            # successful abstention, or a fresh issue clock for failed inference.
            failures.append({"case_id":case["case_id"],"slot":slot["id"],
                             "reason":"FAILED_RUN",
                             "exception_type":type(exc).__name__})
        # Required original private writer callback persists each partial raw
        # checkpoint BEFORE the next controller/inference operation. A write
        # failure stops execution; the preceding checkpoint remains intact.
        partial = prepare_packet(roster,rows,expected,cycle=cycle,
            source_packet_sha256=source_packet["source_packet_sha256"])
        partial["failed_cases"] = list(failures)
        checkpoint(partial)
    packet = prepare_packet(roster,rows,expected,cycle=cycle,
        source_packet_sha256=source_packet["source_packet_sha256"])
    packet["failed_cases"] = failures
    packet["stop"] = stop
    checkpoint(packet)
    return packet

