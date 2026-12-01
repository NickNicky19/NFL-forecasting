"""Fictional technical contracts only; no NFL sources/models/worker writes."""
import copy
import hashlib
import unittest

from nfl_lab.qualified_weekly_inputs_v3 import canonical,commitment
from nfl_lab.weekly_v3_execution_bindings import (
    QUERY_BUILDER_SHA256,NATIVE_IDENTITY,native_query_bridge,
    binding_readiness,delivery_binding,
)

def reference(body):
    return {"bytes":len(body),"sha256":hashlib.sha256(body).hexdigest()}


class ExecutionBindingsTests(unittest.TestCase):
    def setUp(self):
        self.row={"season":2026,"week":13,"game_id":"g","player_id":"p",
            "sleeper_id":"s","team":"T","opponent":"O","position":"QB",
            "cutoff_utc":"2026-12-04T00:45:00Z",
            "kickoff_utc":"2026-12-04T01:15:00Z","identity_status":NATIVE_IDENTITY}
        self.packet={"queries":[self.row],"quarantine":[],"no_remaining_game":[],
            "coverage":{"schema_version":"weekly-current-query-v1","season":2026,
                "week":13,"input_cutoff_utc":"2026-12-04T00:45:00Z",
                "offered_rows":1,"quarantined_rows":0,"no_remaining_game_rows":0,
                "retained_weekly_skill_rows":1}}
        self.body=b"fictional-native-body"
        self.supplier={"query_body":reference(self.body),
            "query_builder_sha256":QUERY_BUILDER_SHA256,
            "decoded_packet_sha256":commitment(self.packet),
            "roster_body_sha256":"roster",
            "identity_bridge":[{"game_id":"g","player_id":"p","sleeper_id":"s",
                                "native_event_id":"event"}]}
        self.receipt={"sha256":"roster","retrieved_utc":"2026-12-04T00:20:00Z"}

    def bridge(self):
        return native_query_bridge(self.packet,self.body,self.supplier,self.receipt,
            season=2026,week=13,cohort_games={"g"},
            information_cutoff_utc="2026-12-04T00:25:00Z",
            native_query_cutoff_utc="2026-12-04T00:45:00Z",
            actual_now_utc="2026-12-04T00:30:00Z")

    def test_native_mapping_preserves_three_distinct_clocks_and_sidecar(self):
        result=self.bridge()
        self.assertEqual(result["rows"][0]["identity_status"],"SOURCE_EXACT")
        self.assertEqual(result["rows"][0]["roster_observed_utc"],self.receipt["retrieved_utc"])
        self.assertEqual(result["native_sidecar"]["native_query_cutoff_utc"],"2026-12-04T00:45:00Z")
        self.assertEqual(result["native_sidecar"]["actual_information_asof_utc"],"2026-12-04T00:25:00Z")
        self.assertEqual(result["native_sidecar"]["identity_bridge"][0]["sleeper_id"],"s")

    def test_wrong_projection_body_or_roster_fails(self):
        for field in ("decoded_packet_sha256","roster_body_sha256"):
            old=self.supplier[field];self.supplier[field]="wrong"
            with self.assertRaises(ValueError):self.bridge()
            self.supplier[field]=old
        self.body=b"different"
        with self.assertRaises(ValueError):self.bridge()

    def test_native_schema_is_not_general_identity_upgrade(self):
        self.packet["queries"][0]["identity_status"]="name_guess"
        self.supplier["decoded_packet_sha256"]=commitment(self.packet)
        with self.assertRaises(ValueError):self.bridge()

    def test_full_native_denominator_remains_required(self):
        self.packet["coverage"]["retained_weekly_skill_rows"]=2
        self.supplier["decoded_packet_sha256"]=commitment(self.packet)
        with self.assertRaises(ValueError):self.bridge()

    def test_other_games_are_explicitly_outside_common_cohort(self):
        self.packet["queries"][0]["game_id"]="other"
        self.supplier["identity_bridge"][0]["game_id"]="other"
        self.supplier["decoded_packet_sha256"]=commitment(self.packet)
        result=self.bridge()
        self.assertEqual(result["rows"],[])
        self.assertEqual(len(result["native_sidecar"]["outside_cohort"]),1)

    def binding_fixture(self):
        roster={"frozen":"fixture"};rbody=canonical(roster);request=b"private-fictional"
        originrow={"game":"g","cutoff_UTC":"2026-12-04T00:45:00Z",
            "deadline_UTC":"2026-12-04T01:00:00Z","kickoff_UTC":"2026-12-04T01:15:00Z"}
        origin=canonical([originrow])
        b={"roster":{**reference(rbody),"canonical_sha256":commitment(roster)},
            "private_request":reference(request),
            "common_origin":{"body":reference(origin),"game":"g","commit":"fixture",
                             "selected_origin_sha256":commitment(originrow)},
            "native_contract_sha256":"native-contract",
            "generic_C_allocation_disposition":"NOT_ADOPTED_NOT_ADDITIVE",
            "execution_account_id":"fixture-A","approved_limits_sha256":"limits"}
        c={"owner":"C","roster_body_sha256":reference(rbody)["sha256"],
            "roster_canonical_sha256":commitment(roster),
            "private_request_scope":"EXACT_BODY_RECEIVED",
            "private_request_sha256":reference(request)["sha256"],
            "private_request_bytes":len(request),
            "common_origin_body_sha256":reference(origin)["sha256"],
            "accepted_native_contract_sha256":"native-contract",
            "actual_product_mapping_accepted":True}
        account={"owner":"A","state":"OPENED_OWNER_APPROVED","account_id":"fixture-A",
            "request_sha256":reference(request)["sha256"],
            "roster_canonical_sha256":commitment(roster),"fits":0,
            "approved_limits_sha256":"limits","charge_ledger_sha256":"ledger",
            "opening_proof_sha256":"proof"}
        args=dict(roster_body=rbody,roster=roster,request_body=request,
            coordinator_receipt=c,opened_account=account,origin_body=origin)
        return b,args

    def test_public_ack_or_hash_awareness_is_not_private_body_receipt(self):
        b,args=self.binding_fixture()
        self.assertEqual(binding_readiness(b,**args)["state"],
                         "BINDINGS_RECONCILED_NOT_YET_CURRENT_INPUT_READY")
        args["coordinator_receipt"]["private_request_scope"]="HASH_ONLY"
        with self.assertRaises(ValueError):binding_readiness(b,**args)

    def test_generic_request_and_unopened_account_cannot_authorize(self):
        b,args=self.binding_fixture()
        args["opened_account"]["state"]="REQUEST_ONLY"
        with self.assertRaises(ValueError):binding_readiness(b,**args)
        args["opened_account"]["state"]="OPENED_OWNER_APPROVED"
        args["opened_account"]["fits"]=12
        with self.assertRaises(ValueError):binding_readiness(b,**args)

    def test_native_earlier_persistence_and_late_server_proof_are_distinct(self):
        b,fixture=self.binding_fixture()
        origin={"game":"g","cutoff_UTC":"2026-12-04T00:45:00Z",
            "deadline_UTC":"2026-12-04T01:00:00Z","kickoff_UTC":"2026-12-04T01:15:00Z"}
        kw=dict(information_asof_utc="2026-12-04T00:25:00Z",
            native_query_cutoff_utc="2026-12-04T00:45:00Z",
            feature_persisted_utc="2026-12-04T00:30:00Z",
            issued_utc="2026-12-04T00:35:00Z",expiry_utc="2026-12-04T00:45:00Z",
            native_local_persisted_utc="2026-12-04T00:40:00Z",
            public_server_persisted_utc="2026-12-04T00:55:00Z",accepted_native_horizon=True,
            acceptance_receipt=fixture["coordinator_receipt"])
        self.assertEqual(delivery_binding(b,origin,**kw)["lane"],
            "PRIMARY_COMMON_COMPARISON_ELIGIBLE_RESEARCH_SHADOW")
        self.assertEqual(delivery_binding(b,origin,**kw)["current_consumer_state"],
            "EXPIRED_NO_CURRENT_CONSUMPTION")
        kw["native_local_persisted_utc"]="2026-12-04T00:46:00Z"
        self.assertEqual(delivery_binding(b,origin,**kw)["lane"],"LATE_ORIGIN_SHADOW")
        kw["native_local_persisted_utc"]="2026-12-04T00:40:00Z"
        kw["accepted_native_horizon"]=False
        self.assertEqual(delivery_binding(b,origin,**kw)["lane"],"NATIVE_HORIZON_SHADOW")
        kw["accepted_native_horizon"]="False"
        with self.assertRaises(ValueError):delivery_binding(b,origin,**kw)
        kw["accepted_native_horizon"]=True
        old=kw["acceptance_receipt"];kw["acceptance_receipt"]=None
        with self.assertRaises(ValueError):delivery_binding(b,origin,**kw)
        kw["acceptance_receipt"]=old
        with self.assertRaises(ValueError):
            delivery_binding(b,{**origin,"deadline_UTC":"2026-12-04T01:10:00Z"},**kw)
        kw["feature_persisted_utc"]="2026-12-04T00:20:00Z"
        with self.assertRaises(ValueError):delivery_binding(b,origin,**kw)


if __name__ == "__main__":unittest.main()
