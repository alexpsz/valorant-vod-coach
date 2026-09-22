"""Synthetic API bridge checks, never model or coaching-quality qualification.

Uses stat-only fake sources and generated PNGs in ignored work/vod-runs. Every
transport is fake; accidental default HTTP use fails the test before networking.
"""
from __future__ import annotations

import base64
import copy
import json
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

import test_analysis_runtime as fixtures
from test_decision_runtime import case_fixture
from valorant_analysis import case_api, decision_api as api, decision_runtime as decisions, providers, runtime
from valorant_analysis.capabilities import Hold, validate_data, validate_schema
from valorant_analysis.contracts import AnalysisError, read_json, sha256, write_json


def case_action():
    case = case_fixture()
    case["judgments"][0].update(contrary_observation_ids=[], alternative=None,
                              order=None, conditional_premise_ids=[], conditions=None)
    return {"action": "case", "case": case, "request": None, "stop": None}


class DecisionApiTests(unittest.TestCase):
    stamp = fixtures.AnalysisRuntimeTests.stamp
    assessment = fixtures.AnalysisRuntimeTests.assessment

    def setUp(self):
        fixtures.AnalysisRuntimeTests.setUp(self)
        self.no_http = patch.object(providers, "http_transport", side_effect=AssertionError("No real HTTP allowed"))
        self.no_http.start()
        self.addCleanup(self.no_http.stop)
        self.sent = []
        self.configure()

    def tearDown(self):
        fixtures.AnalysisRuntimeTests.tearDown(self)

    def configure(self, provider="ollama", cloud=False, probe=True):
        self.profile = {"id": "fixture", "label": "Pure synthetic fixture", "provider": provider,
            "endpoint": "https://fixture.invalid/v1" if cloud else "http://127.0.0.1:11434",
            "model": "fixture-vision", "deployment": "cloud" if cloud else "local",
            "api_key_env": "VALORANT_SYNTHETIC_KEY" if cloud else None,
            "capabilities": {"declared": {"text": True, "image": True, "multi_image": True,
                                          "json_schema": True, "audio": False, "video": False}}}
        self.config = self.root / "config/analysis.local.json"
        write_json(self.config, {"schema_version": "valorant-analysis-config.v1", "profiles": [self.profile]})
        if probe:
            with patch.object(providers, "probe", return_value={"status": "OK", "protocol_probe": "PASS"}):
                case_api.probe_profile(self.root, "fixture")

    def packet(self, **kwargs):
        request, image, ledger = fixtures.AnalysisRuntimeTests.evidence(self, **kwargs)
        # Genuine tiny synthetic PNG; no user's frames or annotations are used.
        image.write_bytes(base64.b64decode(providers._png((255, 0, 0))))
        row = json.loads(ledger.read_text(encoding="utf-8"))
        row["assets"][0]["sha256"] = sha256(image)
        ledger.write_text(json.dumps(row) + "\n", encoding="utf-8")
        packet = runtime.create_packet(self.run, request, self.root)
        return packet, image, ledger

    def prepare(self, **changes):
        request = {"profile_id": "fixture", "case_ids": [],
                   "image_refs": [{"packet_id": "packet-pov", "evidence_id": "e-pov"}],
                   "instruction": "Inspect the synthetic red image only.", "max_output_tokens": 2048}
        request.update(changes)
        return api.prepare_step(self.run, request, self.root)

    def envelope(self, action, provider=None):
        provider = provider or self.profile["provider"]
        raw = json.dumps(action)
        if provider == "ollama":
            return {"model": "fixture-vision", "done": True, "done_reason": "stop", "message": {"content": raw}}
        if provider == "openai_chat":
            return {"model": "fixture-vision", "choices": [{"finish_reason": "stop", "message": {"content": raw}}]}
        if provider == "openai_responses":
            return {"model": "fixture-vision", "status": "completed", "output": [{"type": "message",
                    "content": [{"type": "output_text", "text": raw}]}]}
        if provider == "gemini":
            return {"modelVersion": "fixture-vision", "candidates": [{"finishReason": "STOP",
                    "content": {"parts": [{"text": raw}]}}]}
        return {"model": "fixture-vision", "stop_reason": "end_turn", "content": [{"type": "text", "text": raw}]}

    def transport(self, action=None, callback=None):
        action = action if action is not None else case_action()
        def send(method, url, headers, body, timeout, max_response_bytes):
            self.sent.append({"method": method, "url": url, "body": body})
            if callback:
                callback(url)
            if url.endswith("/api/show"):
                return {"details": {"format": "gguf"}, "model_info": {"general.architecture": "fixture"}}
            return self.envelope(action)
        return send

    def execute(self, job, **changes):
        kwargs = {"plan_sha256": job["plan_sha256"], "approve_transfer": True,
                  "project_root": self.root, "transport": self.transport()}
        kwargs.update(changes)
        return api.execute_step(self.run, job["step_id"], **kwargs)

    def assert_hold(self, code, operation):
        with self.assertRaises((AnalysisError, Hold)) as caught:
            operation()
        self.assertEqual(getattr(caught.exception, "code", str(caught.exception)), code)

    def existing_case(self):
        self.packet()
        return decisions.submit_case(self.run, case_fixture(), self.root)

    def stop_action(self, case_id="case-1"):
        return {"action": "stop", "case": None, "request": None,
                "stop": {"stop_id": "stop-1", "case_id": case_id, "reason": "UNKNOWN_IMMATERIAL",
                         "explanation": "Synthetic local scope only.", "unresolved_dependencies": ["wider context"]}}

    def test_exact_artifacts_and_one_generate_reuses_run(self):
        self.packet()
        before = runtime.load_run(self.run, self.root)
        job = self.prepare()
        self.assertEqual(job["plan_sha256"], sha256(job["plan_path"]))
        self.assertEqual(self.sent, [])
        self.assertEqual(job["plan"]["max_wire_calls"], 2)
        with patch.object(providers, "generate", wraps=providers.generate) as generate:
            result = self.execute(job)
        self.assertEqual(generate.call_count, 1)
        self.assertEqual(result["state"], "STEP_APPLIED", result)
        self.assertEqual(len(self.sent), 2)
        self.assertTrue(self.sent[0]["url"].endswith("/api/show"))
        for call, expected in zip(self.sent, job["plan"]["wire_calls"]):
            import hashlib
            self.assertEqual(hashlib.sha256(call["body"]).hexdigest(), expected["body_sha256"])
        after = runtime.load_run(self.run, self.root)
        self.assertEqual((after["run_id"], after["scope"], after["phase"]),
                         (before["run_id"], before["scope"], before["phase"]))
        self.assertEqual(decisions.check_cases(self.run, self.root)["status"], "PASS")
        self.assertEqual(result["coaching_acceptance"], "NOT_ASSESSED")
        self.assertFalse(result["global_completion"])
        payload = Path(job["payload_path"]).read_text(encoding="utf-8")
        self.assertNotIn(str(self.root), payload)
        for source in self.sources:
            self.assertNotIn(source["path"], payload)
        self.assert_hold("HOLD_API_ALREADY_ATTEMPTED", lambda: self.execute(job))
        self.assertEqual(len(self.sent), 2)

    def test_consent_probe_and_cloud_default_send_zero(self):
        self.packet()
        job = self.prepare()
        self.assert_hold("HOLD_TRANSFER_CONSENT_REQUIRED", lambda: self.execute(job, approve_transfer=False))
        self.assert_hold("HOLD_TRANSFER_CONSENT_REQUIRED", lambda: self.execute(job, approve_transfer=1))
        self.assert_hold("HOLD_TRANSFER_CONSENT_REQUIRED", lambda: self.execute(job, plan_sha256="wrong"))
        case_api._protocol_path(self.root, self.profile).unlink()
        self.assert_hold("HOLD_PROTOCOL_PROBE_REQUIRED", lambda: self.execute(job))
        self.configure("openai_responses", cloud=True)
        cloud = self.prepare()
        self.assert_hold("HOLD_CLOUD_CONSENT_REQUIRED", lambda: self.execute(cloud))
        self.assertEqual(self.sent, [])

    def test_multi_provider_strict_json_wire_and_shared_stop(self):
        self.existing_case()
        validate_schema(api.ACTION_SCHEMA)
        with patch.dict(os.environ, {"VALORANT_SYNTHETIC_KEY": "fake-test-key"}):
            for provider in ("ollama", "openai_chat", "openai_responses", "gemini", "anthropic"):
                with self.subTest(provider=provider):
                    self.configure(provider, cloud=provider != "ollama")
                    job = self.prepare(case_ids=["case-1"], image_refs=[])
                    action = self.stop_action()
                    action["stop"]["stop_id"] = "stop-" + provider
                    result = self.execute(job, allow_cloud=provider != "ollama", transport=self.transport(action))
                    self.assertEqual(result["state"], "STEP_APPLIED", result)
                    wire = read_json(job["wire_payload_path"])
                    schema = (wire["format"] if provider == "ollama" else
                              wire["response_format"]["json_schema"]["schema"] if provider == "openai_chat" else
                              wire["text"]["format"]["schema"] if provider == "openai_responses" else
                              wire["generationConfig"]["responseJsonSchema"] if provider == "gemini" else
                              wire["output_config"]["format"]["schema"])
                    self.assertEqual(schema, api.ACTION_SCHEMA)
                    validate_data(case_action(), schema)

    def test_conditional_judgment_schema_preserves_shared_contract(self):
        self.packet()
        action = case_action()
        case = action["case"]
        case["premises"] = [{"premise_id": "route", "name": "route_safe", "status": "UNKNOWN",
            "source_id": "pov", "valid_window_ms": [500, 2000], "observation_ids": [], "premise_ids": [],
            "value": None, "interval_ms": None}]
        condition = "If the route is safe,"
        case["judgments"][0].update(status="INFERRED", strength="CONDITIONAL", kind="TACTICAL_COMPARISON",
            premise_ids=["route"], conditional_premise_ids=["route"], conditions=condition,
            alternative="The route may be unsafe.", statement=condition + " this option could be considered.")
        case["options"] = [{"option_id": "option-1", "action": "Synthetic conditional action", "premise_ids": ["route"],
                            "feasibility": "CONDITIONAL", "conditions": condition, "timing": None}]
        case["judgments"][0]["option_ids"] = ["option-1"]
        case["report_mapping"][0]["text"] = case["judgments"][0]["statement"]
        validate_data(action, api.ACTION_SCHEMA)
        result = self.execute(self.prepare(), transport=self.transport(action))
        self.assertEqual(result["state"], "STEP_APPLIED", result)
        self.assertEqual(read_json(result["result_path"])["case"]["judgments"][0]["conditions"], condition)

    def test_recursive_premise_dependencies_survive_api_application(self):
        self.packet()
        action = case_action()
        action["case"]["premises"] = [{"premise_id": pid, "name": pid, "status": "KNOWN", "value": "Synthetic supported cue",
            "source_id": "pov", "valid_window_ms": [500, 2000], "observation_ids": ["obs-1"],
            "premise_ids": dependencies, "interval_ms": None} for pid, dependencies in (("base", []), ("dependent", ["base"]))]
        action["case"]["judgments"][0]["premise_ids"] = ["dependent"]
        result = self.execute(self.prepare(), transport=self.transport(action))
        self.assertEqual(result["state"], "STEP_APPLIED", result)
        self.assertEqual(read_json(result["result_path"])["case"]["premises"][1]["premise_ids"], ["base"])

    def test_artifact_profile_frame_and_source_changes_block_before_send(self):
        _, image, _ = self.packet()
        job = self.prepare()
        for field in ("plan_path", "payload_path", "wire_payload_path"):
            p = Path(job[field])
            original = p.read_bytes()
            p.write_bytes(original + b" ")
            with self.assertRaises(AnalysisError):
                self.execute(job)
            p.write_bytes(original)
        original = self.config.read_bytes()
        config = read_json(self.config)
        config["profiles"][0]["model"] = "changed-model"
        write_json(self.config, config)
        self.assert_hold("HOLD_API_CONFIGURATION_CHANGED", lambda: self.execute(job))
        self.config.write_bytes(original)
        original = image.read_bytes()
        image.write_bytes(original + b"changed")
        with self.assertRaises(AnalysisError):
            self.execute(job)
        image.write_bytes(original)
        source = Path(self.sources[0]["path"])
        stat, original = source.stat(), source.read_bytes()
        try:
            source.write_bytes(original + b"changed")
            with self.assertRaises(AnalysisError):
                self.execute(job)
        finally:
            source.write_bytes(original)
            os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(self.sent, [])

    def test_change_after_metadata_blocks_inference(self):
        self.packet()
        job = self.prepare()
        original = self.config.read_bytes()
        def alter(url):
            if url.endswith("/api/show"):
                changed = read_json(self.config)
                changed["profiles"][0]["model"] = "changed-model"
                write_json(self.config, changed)
        try:
            result = self.execute(job, transport=self.transport(callback=alter))
        finally:
            self.config.write_bytes(original)
        self.assertEqual(result["state"], "HOLD_TRANSFER_VALIDATION", result)
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn("decision_runtime", runtime.load_run(self.run, self.root))

    def test_request_records_need_without_automatic_media_execution(self):
        self.existing_case()
        action = {"action": "request", "case": None, "stop": None, "request": {
            "request_id": "need-1", "case_id": "case-1", "event_id": "event-1", "source_id": "pov",
            "window_ms": [500, 1500], "modality": "AUDIO", "sampling": "DENSE", "question": "Is a cue audible?",
            "purpose": "VERIFY_OBSERVATION", "observation_ids": ["obs-1"], "explanation_ids": [], "page_size": 1}}
        result = self.execute(self.prepare(case_ids=["case-1"], image_refs=[]), transport=self.transport(action))
        self.assertEqual(result["state"], "STEP_APPLIED", result)
        saved = read_json(result["result_path"])
        self.assertEqual(saved["status"], "HOLD_AUDIO_EVIDENCE_UNIMPLEMENTED")
        self.assertEqual(saved["media_execution"], "NOT_STARTED")
        self.assertFalse(saved["source_media_upload"])

    def test_invalid_json_and_tactical_contract_never_partially_apply(self):
        self.packet()
        invalid_actions = []
        extra = case_action()
        extra["shell"] = "arbitrary command"
        invalid_actions.append(extra)
        two = case_action()
        two["stop"] = self.stop_action()["stop"]
        invalid_actions.append(two)
        future = case_action()
        future["case"]["decision_ms"] = 999
        invalid_actions.append(future)
        native = case_action()
        native["case"]["judgments"][0]["kind"] = "STOP_SHOT"
        invalid_actions.append(native)
        invalid_actions.append(self.stop_action())  # Existing case was not supplied.
        for action in invalid_actions:
            with self.subTest(action=action["action"]):
                before = sha256(self.run)
                result = self.execute(self.prepare(), transport=self.transport(action))
                self.assertIn(result["state"], {"HOLD_ACTION_INVALID", "HOLD_PROVIDER_RESULT"}, result)
                self.assertEqual(sha256(self.run), before)
                self.assertFalse((self.run.parent / "decision-runtime/cases").exists())

    def test_selected_context_limits_unchanged_and_changed_evidence(self):
        receipt = self.existing_case()["receipt"]
        action = case_action()
        action["case"].update(revision=2, previous_revision_sha256=receipt["sha256"], revision_reason="Synthetic revision")
        job = self.prepare(case_ids=["case-1"], image_refs=[])
        changed = copy.deepcopy(action)
        changed["case"]["observations"][0]["statement"] = "New visual fact without sent image."
        before = sha256(self.run)
        result = self.execute(job, transport=self.transport(changed))
        self.assertEqual(result["action_error"], "HOLD_UNTRANSMITTED_EVIDENCE")
        self.assertEqual(sha256(self.run), before)
        result = self.execute(self.prepare(case_ids=["case-1"], image_refs=[]), transport=self.transport(action))
        self.assertEqual(result["state"], "STEP_APPLIED", result)

    def test_unselected_registered_case_cannot_be_revised_or_stopped(self):
        receipt = self.existing_case()["receipt"]
        action = case_action()
        action["case"].update(revision=2, previous_revision_sha256=receipt["sha256"], revision_reason="Synthetic revision")
        result = self.execute(self.prepare(), transport=self.transport(action))
        self.assertEqual(result["action_error"], "HOLD_UNTRANSMITTED_CASE")
        result = self.execute(self.prepare(), transport=self.transport(self.stop_action()))
        self.assertEqual(result["action_error"], "HOLD_UNTRANSMITTED_CASE")

    def test_request_budgets_are_explicit_and_never_silently_drop_images(self):
        self.packet()
        self.assert_hold("HOLD_IMAGE_BUDGET", lambda: self.prepare(image_refs=[
            {"packet_id": "packet-pov", "evidence_id": "e-" + str(i)} for i in range(25)]))
        for tokens in (0, True, 8193):
            self.assert_hold("HOLD_API_REQUEST", lambda: self.prepare(max_output_tokens=tokens))
        self.assert_hold("HOLD_API_REQUEST", lambda: self.prepare(arbitrary_path="ignored/private.json"))
        with patch.object(api, "MAX_IMAGE_BYTES", 1):
            self.assert_hold("HOLD_IMAGE_BUDGET", lambda: self.prepare())
        with patch.object(api, "MAX_REQUEST_BYTES", 1):
            self.assert_hold("HOLD_REQUEST_BUDGET", lambda: self.prepare())
        with patch.object(api, "MAX_STEPS", 2):
            self.prepare()
            self.prepare()
            self.assert_hold("HOLD_API_STEP_BUDGET", lambda: self.prepare())
        self.assertEqual(self.sent, [])

    def test_timeout_unknown_and_process_interruption_cannot_retry_or_bypass(self):
        self.packet()
        job = self.prepare()
        def timeout(*args):
            self.sent.append("attempt")
            raise TimeoutError("synthetic uncertain connection")
        result = self.execute(job, transport=timeout)
        self.assertEqual(result["state"], "HOLD_REQUEST_OUTCOME_UNKNOWN")
        self.assert_hold("HOLD_API_ALREADY_ATTEMPTED", lambda: self.execute(job))
        self.assert_hold("HOLD_API_OUTCOME_UNRESOLVED", lambda: self.prepare())
        self.assertEqual(self.sent, ["attempt"])

    def test_concurrent_steps_and_preparation_share_one_run_lock(self):
        self.packet()
        first, second = self.prepare(), self.prepare()
        entered, release = threading.Event(), threading.Event()
        def waiting(url):
            if url.endswith("/api/show"):
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("Test synchronization failed")
        results = []
        thread = threading.Thread(target=lambda: results.append(self.execute(first, transport=self.transport(callback=waiting))))
        thread.start()
        try:
            self.assertTrue(entered.wait(5))
            self.assert_hold("HOLD_API_BUSY", lambda: self.execute(second))
            self.assert_hold("HOLD_API_BUSY", lambda: self.prepare())
            self.assert_hold("HOLD_RUN_BUSY", lambda: decisions.submit_case(self.run, case_fixture(), self.root))
        finally:
            release.set()
            thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results[0]["state"], "STEP_APPLIED", results)
        self.assert_hold("HOLD_RUN_CHANGED", lambda: self.execute(second))
        self.assertEqual(len(self.sent), 2)

    def test_shared_atomic_apply_rejects_late_run_change(self):
        self.packet()
        job = self.prepare()
        real = decisions.submit_case
        def competing_writer(run_path, case, root, **kwargs):
            with runtime._locked(run_path, root) as state:
                state["synthetic_concurrent_change"] = True
                runtime._save(state)
            return real(run_path, case, root, **kwargs)
        with patch.object(decisions, "submit_case", side_effect=competing_writer):
            result = self.execute(job)
        self.assertEqual(result["state"], "HOLD_ACTION_INVALID", result)
        self.assertEqual(result["action_error"], "HOLD_STALE_API_STEP")
        self.assertNotIn("decision_runtime", runtime.load_run(self.run, self.root))

    def test_revision_uses_only_context_actually_sent_to_the_model(self):
        self.existing_case()
        self.configure("openai_chat", cloud=True)
        def revise(method, url, headers, body, timeout, max_response_bytes):
            self.sent.append(url)
            context = json.loads(json.loads(body)["messages"][1]["content"][0]["text"])
            case = context["cases"][0]
            receipt = context["case_revision_receipts"][case["case_id"]]
            case.update(revision=receipt["revision"] + 1, previous_revision_sha256=receipt["sha256"],
                        revision_reason="Only transmitted context used for this synthetic revision.")
            return self.envelope({"action": "case", "case": case, "request": None, "stop": None})
        with patch.dict(os.environ, {"VALORANT_SYNTHETIC_KEY": "fake-test-key"}):
            result = self.execute(self.prepare(case_ids=["case-1"], image_refs=[]), allow_cloud=True, transport=revise)
        self.assertEqual(result["state"], "STEP_APPLIED", result)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(read_json(result["result_path"])["case"]["revision"], 2)

    def test_unreferenced_future_image_still_invalidates_predecision_declaration(self):
        self.packet()
        request, image, ledger = fixtures.AnalysisRuntimeTests.evidence(self, sampling="NATIVE")
        image.write_bytes(base64.b64decode(providers._png((0, 255, 0))))
        row = json.loads(ledger.read_text(encoding="utf-8"))
        row["assets"][0].update(evidence_id="e-later", actual_pts_ms=2200, actual_source_ms=2000,
                                actual_pts=2200, sha256=sha256(image))
        ledger.write_text(json.dumps(row) + "\n", encoding="utf-8")
        request.update(packet_id="packet-later", window_ms=[1800, 2400])
        runtime.create_packet(self.run, request, self.root)
        job = self.prepare(image_refs=[{"packet_id": "packet-pov", "evidence_id": "e-pov"},
                                       {"packet_id": "packet-later", "evidence_id": "e-later"}])
        action = case_action()
        action["case"]["exposure"]["mode"] = "DECLARED_PREDECISION_CONTEXT"
        before = sha256(self.run)
        result = self.execute(job, transport=self.transport(action))
        self.assertEqual(result["action_error"], "HOLD_EXPOSURE_SCOPE")
        self.assertEqual(sha256(self.run), before)
        self.assertIn(b"e-later", self.sent[-1]["body"])
        self.assertEqual(len(json.loads(self.sent[-1]["body"])["messages"][1]["images"]), 2)

    def test_prior_case_exposure_cannot_become_predecision_by_omitting_refs(self):
        receipt = self.existing_case()["receipt"]
        action = case_action()
        action["case"].update(revision=2, previous_revision_sha256=receipt["sha256"], revision_reason="Synthetic revision")
        action["case"]["exposure"]["mode"] = "DECLARED_PREDECISION_CONTEXT"
        result = self.execute(self.prepare(case_ids=["case-1"]), transport=self.transport(action))
        self.assertEqual(result["action_error"], "HOLD_EXPOSURE_SCOPE")

    def test_process_interruption_leaves_durable_inflight_step(self):
        self.packet()
        job = self.prepare()
        second = self.prepare()
        def interrupted(*args):
            raise KeyboardInterrupt("Synthetic process interruption")
        with self.assertRaises(KeyboardInterrupt):
            self.execute(job, transport=interrupted)
        stored = read_json(Path(job["plan_path"]).with_name("step.json"))
        self.assertEqual(stored["state"], "IN_FLIGHT")
        self.assertEqual(stored["attempts"][0]["wire_calls"][0]["state"], "UNKNOWN")
        self.assert_hold("HOLD_API_ALREADY_ATTEMPTED", lambda: self.execute(job))
        self.assert_hold("HOLD_API_OUTCOME_UNRESOLVED", lambda: self.execute(second))
        self.assert_hold("HOLD_API_OUTCOME_UNRESOLVED", lambda: self.prepare())

    def test_unplanned_wire_call_rejected_before_sending_it(self):
        self.packet()
        job = self.prepare()
        def extra(profile, messages, schema, tokens, policy, *, transport):
            body = json.dumps({"model": profile["model"]}).encode()
            transport("POST", profile["endpoint"] + "/api/show", {}, body, 5, 4096)
            transport("POST", profile["endpoint"] + "/unapproved", {}, b"{}", 5, 4096)
        with patch.object(providers, "generate", side_effect=extra):
            result = self.execute(job)
        self.assertEqual(result["state"], "HOLD_TRANSFER_VALIDATION")
        self.assertEqual(len(self.sent), 1)

    def test_malformed_json_and_unknown_action_not_applied(self):
        self.packet()
        for output in ("{broken", json.dumps({"action": "open-replay"})):
            def broken(*args):
                if args[1].endswith("/api/show"):
                    return {"details": {"format": "gguf"}, "model_info": {"general.architecture": "fixture"}}
                return {"model": "fixture-vision", "done": True, "done_reason": "stop", "message": {"content": output}}
            before = sha256(self.run)
            result = self.execute(self.prepare(), transport=broken)
            self.assertEqual(result["state"], "HOLD_PROVIDER_RESULT")
            self.assertEqual(sha256(self.run), before)

    def test_refused_incomplete_or_wrong_model_response_not_applied(self):
        self.packet()
        self.configure("openai_chat", cloud=True)
        responses = [
            {"model": "fixture-vision", "choices": [{"finish_reason": "length", "message": {"content": "{"}}]},
            {"model": "fixture-vision", "choices": [{"finish_reason": "stop", "message": {"refusal": "Declined"}}]},
            {**self.envelope(case_action()), "model": "unapproved-model"},
        ]
        with patch.dict(os.environ, {"VALORANT_SYNTHETIC_KEY": "fake-test-key"}):
            for response in responses:
                before = sha256(self.run)
                result = self.execute(self.prepare(), allow_cloud=True, transport=lambda *args: response)
                self.assertEqual(result["state"], "HOLD_PROVIDER_RESULT")
                self.assertIn(result["provider_status"], {"HOLD_INCOMPLETE_RESPONSE", "HOLD_MODEL_REFUSAL", "HOLD_MODEL_IDENTITY_MISMATCH"})
                self.assertEqual(sha256(self.run), before)

    def test_replay_selected_before_unlock_is_rejected(self):
        self.packet()
        job = self.prepare(image_refs=[{"packet_id": "packet-pov", "evidence_id": "e-pov"}])
        runtime.freeze_pov(self.run, self.assessment(), self.root)
        self.assert_hold("HOLD_RUN_CHANGED", lambda: self.execute(job))
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
