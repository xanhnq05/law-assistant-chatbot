"""Offline trust sources and candidate payloads cross separate entry points."""
from contextlib import nullcontext
from dataclasses import replace
from importlib import import_module
from unittest.mock import Mock

import pytest

from test_revision_preview07g3s import produced, probe
from test_release_verifier07g3x import candidate


@pytest.mark.parametrize("method", ["PROVIDER_INTROSPECTION", "INDEPENDENT_CONFIRMATION"])
def test_operator_ticket_with_bound_grants(candidate, method):
    def configure(verifier, proof, tickets, raw, receipt, ref):
        accessor = replace(verifier.access, review=lambda handles: replace(proof, method=method))
        return replace(verifier, access=accessor), raw, receipt, ref

    result = candidate().run(trust_case=configure)
    assert result["status"] == "PASS" and result["candidate_state"] == "VERIFIED_CANDIDATE"
    assert "access" in result["evidence"]


@pytest.mark.parametrize("reference", ["unknown", "release-id", "inline-reservation", "no-source"])
def test_candidate_cannot_approve_own_wire(candidate, probe, reference):
    def configure(verifier, proof, tickets, raw, receipt, ref):
        chosen = {"unknown": "other-ticket", "release-id": raw["release_id"],
                  "inline-reservation": dict(raw, receipt_sha256="a"*64), "no-source": ref}[reference]
        if reference == "no-source":
            verifier = replace(verifier, reservation_source=None)
        return verifier, raw, receipt, chosen

    result = candidate().run(trust_case=configure)
    assert (result["status"], result["reason_codes"]) == ("BLOCKED", ["RESERVATION_MISSING"])
    assert not probe.calls


@pytest.mark.parametrize("claim", ["owner_id", "corpus_id", "law_id", "revision_id", "receipt"])
def test_rehashed_candidate_cannot_change_operator_pin(candidate, probe, claim):
    def configure(verifier, proof, tickets, raw, receipt, ref):
        c = import_module("release_verifier").contract
        if claim == "receipt":
            receipt["verifier_id"] = "candidate"
        else:
            replacements = {"revision_id":"00000000-0000-0000-0000-000000000000"}
            raw[claim] = replacements.get(claim, "wrong")
            del raw["release_id"]
            m = c.build_manifest(**raw)
            raw = m.model_dump(mode="json")
            receipt.update(release_id=m.release_id, manifest_sha256=c.fingerprint(m))
        return verifier, raw, receipt, ref

    result = candidate().run(trust_case=configure)
    expected = "CANDIDATE_RECEIPT_MISMATCH" if claim == "receipt" else "RESERVATION_MISMATCH"
    assert (result["status"], result["reason_codes"]) == ("FAIL", [expected])
    assert not probe.calls


@pytest.mark.parametrize("fault,reason", [
    ("missing", "READ_ONLY_ACCESS_UNVERIFIED"),
    ("unsupported", "READ_ONLY_ACCESS_UNVERIFIED"),
    ("self_reported", "READ_ONLY_ACCESS_UNVERIFIED"),
    ("same_principal", "READ_ONLY_ACCESS_UNVERIFIED"),
    ("write_grant", "READ_ONLY_ACCESS_UNVERIFIED"),
    ("other_credential", "READ_ONLY_ACCESS_UNVERIFIED"),
    ("wrong_database", "READ_RESOURCE_MISMATCH"),
    ("wrong_index", "READ_RESOURCE_MISMATCH"),
    ("wrong_bucket", "READ_RESOURCE_MISMATCH"),
    ("wrong_authority", "READ_RESOURCE_MISMATCH"),
])
def test_unverified_or_misrouted_handles_block_before_data_access(candidate, probe, fault, reason):
    def configure(verifier, proof, tickets, raw, receipt, ref):
        binding = proof.binding
        first, *rest = binding.readers

        def unsupported(_):
            raise NotImplementedError("provider has no grant introspection")

        if fault == "same_principal":
            binding = replace(binding, readers=(replace(first, principal="writer", credential_id="separate-key"), *rest))
            evidence = replace(proof, binding=binding)
        elif fault == "other_credential":
            binding = replace(binding, readers=(replace(first, credential_id="rotated"), *rest))
            evidence = proof
        elif fault == "write_grant":
            evidence = replace(proof, grants=proof.grants | {(binding.scope.index, "upsert", "another-namespace")})
        elif fault == "self_reported":
            evidence = dict(subject="reader", operations=proof.grants)
        elif fault in {"missing", "unsupported"}:
            evidence = None
        else:
            field = {"wrong_database":"graph", "wrong_index":"index", "wrong_bucket":"originals",
                     "wrong_authority":"index"}[fault]
            resource = getattr(binding.scope, field)
            change = {"authority":"other-project"} if fault == "wrong_authority" else {"name":"other-resource"}
            scope = replace(binding.scope, **{field: replace(resource, **change)})
            binding = replace(binding, scope=scope)
            evidence = replace(proof, binding=binding)

        review = unsupported if fault == "unsupported" else lambda _: evidence
        if fault == "self_reported":
            writer = Mock()
            writer.operations = proof.grants
            writer.subject = "reader"
            # The client declares the old read flags but still exposes writer capability.
            with verifier.access.open_handles(binding.scope) as case_reads:
                assert case_reads.pc is not writer
            handles = replace(case_reads, pc=writer)
            factory = replace(verifier.access, open_handles=lambda _: nullcontext(handles),
                              observe=lambda _: binding, review=review)
        else:
            factory = replace(verifier.access, observe=lambda _: binding, review=review)
        return replace(verifier, access=factory), raw, receipt, ref

    out = candidate().run(trust_case=configure)
    assert (out["status"], out["reason_codes"]) == ("BLOCKED", [reason]), out
    assert not probe.calls


@pytest.mark.parametrize("fault,reason", [
    ("session", "READ_SESSION_CHANGED"),
    ("grants", "READ_ONLY_ACCESS_UNVERIFIED"),
    ("ticket", "RESERVATION_CHANGED"),
    ("during_review", "READ_SESSION_CHANGED"),
])
def test_changes_after_attestation_fail_closed(candidate, probe, fault, reason):
    def configure(verifier, proof, tickets, raw, receipt, ref):
        binding = proof.binding
        first, *rest = binding.readers
        rotated = replace(binding, readers=(replace(first, session_id="reconnected"), *rest))
        checked = False

        def observe(_):
            return rotated if (fault == "session" and probe.calls or fault == "during_review" and checked) else binding

        def review(_):
            nonlocal checked
            checked = True
            return None if fault == "grants" and probe.calls else proof

        def resolve(ticket):
            pin = tickets.get(ticket)
            return replace(pin, corpus_id="reassigned") if fault == "ticket" and probe.calls else pin

        factory = replace(verifier.access, observe=observe, review=review)
        return replace(verifier, reservation_source=resolve, access=factory), raw, receipt, ref

    out = candidate().run(trust_case=configure)
    assert (out["status"], out["reason_codes"], out["candidate_state"]) == ("BLOCKED", [reason], None)
    assert all(op not in {"graph", "list", "query"} for op, _ in probe.calls)
