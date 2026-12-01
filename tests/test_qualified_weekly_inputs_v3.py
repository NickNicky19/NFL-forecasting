from nfl_lab.qualified_weekly_inputs_v3 import (
    typed_forecast, delivery_lane, query_adapter, bind_offer, admit_sources,
    cycle_gate,
    produce_prepared_batch, TARGETS, VERSION,
)
import copy
import hashlib
import unittest

class WeeklyAdapterContractTests(unittest.TestCase):
    def setUp(self):
        self.slot={"id":"pass_td__COUNT_A_MEAN","category":"pass_td",
          "designation":"PRIMARY","model_sha256":"m","procedure_version":"p",
          "functional":"point_mean","feature_order_sha256":"f",
          "source_contract":{"policy":"s"},"input_version":"native-v",
          "training_cutoff_utc":"2026-09-01T00:00:00Z","conditioning":"played",
          "target_contract":"qb_pass_td_fullgame_played","roles":["QB"],"update_rule":"STATIC_FIT_REUSE_IF_CONTRACT_COMPATIBLE"}
        self.q={"season":2026,"week":13,"game_id":"g","player_id":"id","team":"A",
          "opponent":"B","position":"QB","kickoff_utc":"2026-12-04T01:15:00Z",
          "query_source_sha256":"q","roster_observed_utc":"2026-12-03T18:00:00Z",
          "identity_status":"SOURCE_EXACT"}
        self.native={"season":2026,"week":13,"game_id":"g","player_id":"id",
          "model_sha256":"m","procedure_version":"p","functional":"point_mean",
          "source_packet_sha256":"source","query_source_sha256":"q",
          "feature_order_sha256":"f","source_contract":{"policy":"s"},
          "issued_utc":"2026-12-03T19:00:00Z","expiry_utc":"2026-12-03T19:30:00Z",
          "training_cutoff_utc":"2026-09-01T00:00:00Z",
          "feature_max_source_available_utc":"2026-12-03T18:00:00Z",
          "value":0,"value_origin":"EXISTING_TRAINED_PRIOR_MEAN",
          "corrector_application_count":1,"value_field":"expected_mean"}
        self.sources={"source_contract":{"policy":"s"},"input_version":"native-v",
          "information_cutoff_utc":"2026-12-03T18:30:00Z",
          "source_packet_sha256":"source"}
    def row(self,**changes):
        n=dict(self.native);n.update(changes)
        return typed_forecast(self.slot,self.q,n,source_packet=self.sources,
          registered_utc="2026-12-01T00:00:00Z",
          actual_now_utc="2026-12-03T19:01:00Z")
    def receipt(self,at):
        return {"body_sha256":"x","proof_sha256":"proof","kind":"GITHUB_SERVER",
                "persisted_utc":at}
    def policy(self):
        return {"input_cutoff_utc":"2026-12-03T18:30:00Z",
                "issuance_deadline_utc":"2026-12-03T19:05:00Z",
                "native_horizon_compatible":True}
    def test_explicit_zero_survives_without_probability(self):
        r=self.row()
        self.assertEqual(r["value"],0)
        self.assertIsNone(r["probability"])
        self.assertEqual(r["value_origin"],"EXISTING_TRAINED_PRIOR_MEAN")
    def test_null_needs_reason_and_does_not_become_zero(self):
        with self.assertRaises(ValueError):self.row(value=None)
        self.assertIsNone(self.row(value=None,unavailable_reason="MISSING_SOURCE")["value"])
    def test_count_a_correction_and_type_are_exact(self):
        for changes in ({"corrector_application_count":2},{"value_field":"legacy_point"},
                        {"functional":"point_median"},{"value":False},
                        {"value":-1},{"source_packet_sha256":"old"},
                        {"query_source_sha256":"old"}):
            with self.assertRaises(ValueError):self.row(**changes)
    def test_future_information_and_changed_fit_contract_fail(self):
        for changes in ({"feature_max_source_available_utc":"2026-12-03T18:31:00Z"},
                        {"training_cutoff_utc":"2026-12-01T00:00:00Z"}):
            with self.assertRaises(ValueError):self.row(**changes)
        self.sources["input_version"]="repaired-new-version"
        with self.assertRaises(ValueError):self.row()
    def test_primary_vs_late_deadline_and_unpinned(self):
        r=self.row()
        self.assertEqual(delivery_lane(r,self.receipt("2026-12-03T19:04:00Z"),
                         self.policy()),"PRIMARY_COMMON_COMPARISON_ELIGIBLE_RESEARCH_SHADOW")
        self.assertEqual(delivery_lane(r,self.receipt("2026-12-03T19:06:00Z"),
                         self.policy()),"LATE_ORIGIN_SHADOW")
        self.assertEqual(delivery_lane(r,self.receipt("2026-12-03T19:04:00Z"),None),
                         "NATIVE_SHADOW_COMMON_ORIGIN_UNPINNED")
    def test_expired_packet_stays_evidence_not_current_use(self):
        r=self.row()
        self.assertEqual(delivery_lane(r,self.receipt("2026-12-03T19:31:00Z"),self.policy()),
                         "EXPIRED_BEFORE_DELIVERY_SHADOW")
    def test_duplicate_roster_identity_quarantines_both(self):
        x=query_adapter([self.q,self.q],season=2026,week=13,
          information_cutoff_utc="2026-12-03T18:30:00Z",
          actual_now_utc="2026-12-03T19:00:00Z",query_source_sha256="q")
        self.assertEqual(len(x["rows"]),0)
        self.assertEqual(len(x["excluded"]),2)
    def test_roster_status_cannot_become_participation(self):
        q={**self.q,"participation_state":"played","roster_status":"ACT"}
        x=query_adapter([q],season=2026,week=13,
          information_cutoff_utc="2026-12-03T18:30:00Z",
          actual_now_utc="2026-12-03T19:00:00Z",query_source_sha256="q")
        self.assertEqual(x["rows"][0]["participation_state"],"unknown")
    def test_unoffered_side_and_equality_abstain(self):
        r=self.row(value=2)
        offer={"game_id":"g","player_id":"id","category":"pass_td",
          "qualified":True,"book":"declared","period":"full-game","line":2,
          "target_contract":"qb_pass_td_fullgame_played",
          "observed_utc":"2026-12-03T19:00:00Z","offered_sides":["OVER"]}
        self.assertIsNone(bind_offer(r,offer,decision_utc="2026-12-03T19:01:00Z",
                                    maximum_age_seconds=900)["side"])
        offer["line"]=3
        self.assertIsNone(bind_offer(r,offer,decision_utc="2026-12-03T19:01:00Z",
                                    maximum_age_seconds=900)["side"])
    def test_grading_override_not_feature_input(self):
        body=b"{}"
        receipt={"use":"GRADING_ONLY","source_contract":{"policy":"s"},
          "observed_utc":"2026-12-03T18:00:00Z","maximum_age_seconds":3600,
          "bytes":len(body),"sha256":hashlib.sha256(body).hexdigest()}
        with self.assertRaises(ValueError):
            admit_sources({"facts":receipt},{"facts":body},
              source_contract={"policy":"s"},input_version="native-v",
              information_cutoff_utc="2026-12-03T18:30:00Z",
              actual_now_utc="2026-12-03T19:00:00Z",required_names=["facts"])

    def test_bad_clock_quarantines_only_affected_query(self):
        kwargs=dict(season=2026,week=13,
          information_cutoff_utc="2026-12-03T18:30:00Z",
          actual_now_utc="2026-12-03T19:00:00Z",query_source_sha256="q")
        bad={**self.q,"player_id":"bad","roster_observed_utc":None}
        result=query_adapter([self.q,bad],**kwargs)
        self.assertEqual(len(result["rows"]),1)
        self.assertEqual(result["excluded"][0]["reason"],"CLOCK_UNAVAILABLE")

    def test_offer_cannot_precede_forecast(self):
        offer={"game_id":"g","player_id":"id","category":"pass_td",
          "target_contract":"qb_pass_td_fullgame_played","qualified":True,
          "book":"declared","period":"full-game","line":2,
          "observed_utc":"2026-12-03T18:00:00Z","offered_sides":["OVER","UNDER"]}
        with self.assertRaises(ValueError):
            bind_offer(self.row(),offer,decision_utc="2026-12-03T18:59:00Z",
                       maximum_age_seconds=3600)

    def test_target_outcomes_do_not_enter_projected_queries(self):
        kwargs=dict(season=2026,week=13,
          information_cutoff_utc="2026-12-03T18:30:00Z",
          actual_now_utc="2026-12-03T19:00:00Z",query_source_sha256="q")
        before=query_adapter([{**self.q,"target_outcome":0}],**kwargs)
        after=query_adapter([{**self.q,"target_outcome":999,"later_snaps":99}],**kwargs)
        self.assertEqual(before,after)
        self.assertNotIn("target_outcome",before["rows"][0])
    def test_cycle_approval_and_first_attempt_are_preserved(self):
        approval={"approved":True,"roster_sha256":"r",
          "cycles":{"2026-W13":["THU"]},"start_utc":"2026-12-01T00:00:00Z",
          "end_utc":"2026-12-11T00:00:00Z",
          "cumulative_caps":{"cpu":600},"completion_reserves":{"cpu":150}}
        args=dict(cycle="2026-W13",batch="THU",roster_sha256="r",
                  actual_now_utc="2026-12-03T19:00:00Z")
        self.assertEqual(cycle_gate(approval,[],**args),
                         "READY_FOR_EXISTING_OUTER_CONTROLLER")
        ledger=[{"cycle":"2026-W13","batch":"THU","state":"FAILED_RUN",
                 "charges":{"cpu":10}}]
        self.assertEqual(cycle_gate(approval,ledger,**args),
                         "NO_OP_ORIGINAL_ATTEMPT_EXISTS")
        approval["approved"]=False
        with self.assertRaises(ValueError):cycle_gate(approval,[],**args)

    def test_live_bridge_preserves_partial_result_on_controller_stop(self):
        cells={t:{"primary":None,"challengers":[],"unavailable_reason":"fixture"}
               for t in TARGETS}
        cells["pass_td"]={"primary":self.slot,"challengers":[]}
        roster={"schema_version":VERSION+"-roster","categories":cells}
        queries=[self.q,{**self.q,"player_id":"second"}]
        snapshots=[];calls=[]
        def controller(case):
            calls.append(case)
            if len(calls)>1:raise RuntimeError("reserved allowance")
        packet=produce_prepared_batch(roster,queries,self.sources,
          lambda slot,q,sp:{**self.native,"player_id":q["player_id"]},
          cycle="fixture",registered_utc="2026-12-01T00:00:00Z",
          actual_now_utc="2026-12-03T18:50:00Z",controller=controller,
          checkpoint=lambda p:snapshots.append(copy.deepcopy(p)),
          utc_now=lambda:"2026-12-03T19:01:00Z")
        self.assertEqual(packet["coverage"]["available"],1)
        self.assertEqual(packet["coverage"]["not_generated"],1)
        self.assertEqual(packet["stop"]["reason"],"ALLOCATION_OR_LEASE_STOP")
        self.assertEqual(snapshots[0]["coverage"]["expected"],2)
        self.assertEqual(snapshots[0]["rows"],[])
        self.assertEqual(snapshots[1]["rows"][0]["issued_utc"],self.native["issued_utc"])

