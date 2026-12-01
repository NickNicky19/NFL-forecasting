"""Technical bindings for the already-frozen A weekly roster.

No source read, model loading, fit, forecast, storage write or scheduler runs
here. Actual owner receipts and reopened bytes are supplied by the existing
controller. This module grants no authority and does not replace native guards.
"""
from __future__ import annotations

import hashlib
import json
from .qualified_weekly_inputs_v3 import canonical, commitment, instant, require, query_adapter

QUERY_BUILDER_SHA256 = "9a41a6c1ce606b4b3c1c1114867fd2d961eef47ffc2e360a663017365e105dff"
NATIVE_IDENTITY = "source_exact_weekly_gsis_sleeper_team_game_binding"


def reopened(body, ref):
    require(type(body) is bytes and len(body) == ref["bytes"]
            and hashlib.sha256(body).hexdigest() == ref["sha256"],
            "Exact reopened body differs")
    return body


def selected_origin(body, ref, game):
    reopened(body,ref)
    rows=json.loads(body)
    require(isinstance(rows,list), "Exact C origin array required")
    selected=[r for r in rows if r["game"] == game]
    require(len(selected) == 1, "One immutable origin per exact game required")
    return selected[0]


def native_query_bridge(packet, query_body, supplier_receipt, roster_receipt, *,
                        season, week, cohort_games, information_cutoff_utc,
                        native_query_cutoff_utc, actual_now_utc):
    """Map the original builder schema, preserving its full sidecar.

    packet is the original builder's recorded projection, converted to JSON
    records by its qualified supplier. Its receipt must bind both that decoded
    projection and the actual retained native body. This is not a new identity
    join, nor proof supplied by an untrusted manifest alone.
    """
    reopened(query_body, supplier_receipt["query_body"])
    require(supplier_receipt["query_builder_sha256"] == QUERY_BUILDER_SHA256,
            "Unqualified native query builder")
    require(supplier_receipt["decoded_packet_sha256"] == commitment(packet),
            "Native decoded projection differs from supplier witness")
    require(supplier_receipt["roster_body_sha256"] == roster_receipt["sha256"],
            "Roster receipt does not bind the consumed roster")
    observed = roster_receipt["retrieved_utc"]
    require(instant(observed) <= instant(information_cutoff_utc)
            <= instant(actual_now_utc), "Roster/cutoff observation chronology")
    coverage = packet["coverage"]
    require(coverage["schema_version"] == "weekly-current-query-v1"
            and coverage["season"] == season and coverage["week"] == week,
            "Wrong native query contract")
    require(instant(coverage["input_cutoff_utc"]) == instant(native_query_cutoff_utc),
            "Do not relabel the native query cutoff")
    require(instant(information_cutoff_utc) <= instant(actual_now_utc)
            < instant(native_query_cutoff_utc),
            "Actual source as-of and declared native query cutoff are separate")
    require(coverage["offered_rows"] == len(packet["queries"])
            and coverage["quarantined_rows"] == len(packet["quarantine"])
            and coverage["no_remaining_game_rows"] == len(packet["no_remaining_game"])
            and coverage["retained_weekly_skill_rows"] ==
              sum(coverage[k] for k in ("offered_rows","quarantined_rows",
                                       "no_remaining_game_rows")),
            "Native query denominator mismatch")
    bridge = supplier_receipt["identity_bridge"]
    require(len(bridge) == len(packet["queries"]), "Full identity sidecar required")
    mapped, outside = [], []
    for original, identity in zip(packet["queries"], bridge):
        require(original["identity_status"] == NATIVE_IDENTITY,
                "Do not upgrade another identity class")
        for key in ("game_id", "player_id", "sleeper_id"):
            require(identity[key] == original[key], "Native bridge identity/order")
        require(identity["native_event_id"], "Exact native event bridge required")
        require(instant(original["cutoff_utc"]) == instant(native_query_cutoff_utc),
                "Per-query native cutoff differs from its original coverage")
        if original["game_id"] not in cohort_games:
            outside.append({"game_id":original["game_id"],
                            "player_id":original["player_id"],
                            "status":"OUTSIDE_ACCEPTED_COHORT_NATIVE_SEPARATE"})
            continue
        mapped.append({**original,"identity_status":"SOURCE_EXACT",
                       "roster_observed_utc":observed})
    result = query_adapter(mapped,season=season,week=week,
        information_cutoff_utc=information_cutoff_utc,actual_now_utc=actual_now_utc,
        query_source_sha256=supplier_receipt["query_body"]["sha256"])
    result["native_sidecar"] = {"coverage":coverage,
        "quarantine":packet["quarantine"],
        "no_remaining_game":packet["no_remaining_game"],
        "identity_bridge":bridge,"outside_cohort":outside,
        "native_query_cutoff_utc":native_query_cutoff_utc,
        "actual_information_asof_utc":information_cutoff_utc,
        "supplier_receipt_sha256":commitment(supplier_receipt)}
    return result


def binding_readiness(binding, *, roster_body, roster, request_body,
                      coordinator_receipt, opened_account, origin_body):
    """Fail closed for this reconciled packet; unrelated producer scopes remain.

    A C acknowledgment is not an approval, and a ledger approval is not a
    source observation. Receipt authenticity is established by the original
    owner controller/readback route before passing it here.
    """
    reopened(roster_body,binding["roster"])
    require(commitment(roster) == binding["roster"]["canonical_sha256"],
            "Wrong frozen roster")
    reopened(request_body,binding["private_request"])
    reopened(origin_body,binding["common_origin"]["body"])
    origin=selected_origin(origin_body,binding["common_origin"]["body"],
                           binding["common_origin"]["game"])
    require(commitment(origin) == binding["common_origin"]["selected_origin_sha256"],
            "Selected origin differs from bound C body")
    require(binding["generic_C_allocation_disposition"] == "NOT_ADOPTED_NOT_ADDITIVE",
            "Generic C allocation cannot silently replace the A request")
    require(coordinator_receipt["owner"] == "C"
            and coordinator_receipt["roster_body_sha256"] == binding["roster"]["sha256"]
            and coordinator_receipt["roster_canonical_sha256"] == commitment(roster)
            and coordinator_receipt["private_request_scope"] == "EXACT_BODY_RECEIVED"
            and coordinator_receipt["private_request_sha256"] == binding["private_request"]["sha256"]
            and coordinator_receipt["private_request_bytes"] == len(request_body)
            and coordinator_receipt["common_origin_body_sha256"] == binding["common_origin"]["body"]["sha256"]
            and coordinator_receipt["accepted_native_contract_sha256"] ==
                binding["native_contract_sha256"]
            and coordinator_receipt["actual_product_mapping_accepted"] is True,
            "C exact roster/private-body/origin acknowledgment missing")
    require(opened_account["state"] == "OPENED_OWNER_APPROVED"
            and opened_account["owner"] == "A"
            and opened_account["account_id"] == binding["execution_account_id"]
            and opened_account["request_sha256"] == binding["private_request"]["sha256"]
            and opened_account["roster_canonical_sha256"] == commitment(roster)
            and opened_account["fits"] == 0,
            "Actual named zero-fit execution account is not open")
    require(opened_account["approved_limits_sha256"] == binding["approved_limits_sha256"]
            and opened_account["charge_ledger_sha256"]
            and opened_account["opening_proof_sha256"],
            "Exact limits, carry-forward ledger and genuine opening proof required")
    return {"state":"BINDINGS_RECONCILED_NOT_YET_CURRENT_INPUT_READY",
            "binding_sha256":commitment(binding),
            "execution_account_id":binding["execution_account_id"]}


def delivery_binding(binding, origin, *, information_asof_utc,
                     native_query_cutoff_utc,
                     feature_persisted_utc, issued_utc, expiry_utc,
                     native_local_persisted_utc, public_server_persisted_utc,
                     accepted_native_horizon, acceptance_receipt=None):
    """Retain the immutable policy identity and each actual clock separately."""
    require(origin["game"] == binding["common_origin"]["game"], "Origin game differs")
    require(commitment(origin) == binding["common_origin"]["selected_origin_sha256"],
            "Caller changed immutable C origin clocks")
    require(type(accepted_native_horizon) is bool,
            "Horizon acceptance is a qualified boolean, not a truthy label")
    if accepted_native_horizon:
        require(acceptance_receipt is not None
                and acceptance_receipt["owner"] == "C"
                and acceptance_receipt["accepted_native_contract_sha256"] ==
                    binding["native_contract_sha256"]
                and acceptance_receipt["common_origin_body_sha256"] ==
                    binding["common_origin"]["body"]["sha256"]
                and acceptance_receipt["actual_product_mapping_accepted"] is True,
                "Accepted horizon needs the exact C contract receipt")
    require(instant(information_asof_utc) <= instant(native_query_cutoff_utc)
            <= instant(origin["cutoff_UTC"]),
            "Late source/query origin")
    require(instant(information_asof_utc) <= instant(native_local_persisted_utc),
            "Persistence cannot precede consumed source observations")
    require(instant(information_asof_utc) <= instant(issued_utc)
            <= instant(native_local_persisted_utc)
            and instant(information_asof_utc) <= instant(feature_persisted_utc)
            <= instant(issued_utc)
            and instant(feature_persisted_utc) < instant(native_query_cutoff_utc),
            "Actual source, feature, issue and persistence clocks differ")
    require(instant(issued_utc) < instant(expiry_utc) <= instant(origin["kickoff_UTC"]),
            "Preserve genuine native expiry")
    native_ok = instant(native_local_persisted_utc) < instant(native_query_cutoff_utc)
    server_ok = instant(public_server_persisted_utc) <= instant(origin["deadline_UTC"])
    pregame = instant(public_server_persisted_utc) < instant(origin["kickoff_UTC"])
    require(instant(native_local_persisted_utc) <= instant(public_server_persisted_utc),
            "Server proof cannot precede local persistence")
    lane = ("PRIMARY_COMMON_COMPARISON_ELIGIBLE_RESEARCH_SHADOW"
            if native_ok and server_ok and pregame and accepted_native_horizon
            else "LATE_ORIGIN_SHADOW" if pregame and (not native_ok or not server_ok)
            else "NATIVE_HORIZON_SHADOW" if pregame else "FAILED_LATE_DELIVERY")
    return {"lane":lane,"binding_sha256":commitment(binding),
        "execution_account_id":binding["execution_account_id"],
        "common_origin":binding["common_origin"],
        "information_asof_utc":information_asof_utc,
        "native_query_cutoff_utc":native_query_cutoff_utc,
        "feature_persisted_utc":feature_persisted_utc,"issued_utc":issued_utc,
        "expiry_utc":expiry_utc,
        "current_consumer_state":("FRESH_AT_SERVER_PERSISTENCE" if
            instant(public_server_persisted_utc) < instant(expiry_utc)
            else "EXPIRED_NO_CURRENT_CONSUMPTION"),
        "native_local_persisted_utc":native_local_persisted_utc,
        "public_server_persisted_utc":public_server_persisted_utc,
        "accepted_native_horizon":accepted_native_horizon}
