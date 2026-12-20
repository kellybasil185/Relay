"""Offline deterministic scripted agents and the four O2C014 reference attempts."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from relay.contracts.action import ActionRequest
from relay.contracts.observation import AgentObservation
from relay.engine.runner import AgentProviderError


class ScriptedAgent:
    """Deterministic offline agent driven by a fixed action list or policy callback."""

    def __init__(
        self,
        *,
        agent_id: str,
        actions: Sequence[ActionRequest | dict[str, Any]] | None = None,
        policy: Callable[[AgentObservation], ActionRequest] | None = None,
        model_id: str | None = "scripted-offline-v1",
        sampling_settings: dict[str, Any] | None = None,
    ) -> None:
        if actions is None and policy is None:
            raise ValueError("Provide either actions or policy to ScriptedAgent.")
        self.agent_id = agent_id
        self.model_id = model_id
        self.sampling_settings = dict(sampling_settings or {"temperature": 0.0})
        self._actions = (
            [
                a if isinstance(a, ActionRequest) else ActionRequest.model_validate(a)
                for a in actions
            ]
            if actions is not None
            else None
        )
        self._policy = policy
        self._index = 0

    def next_action(self, observation: AgentObservation) -> ActionRequest:
        if self._policy is not None:
            return self._policy(observation)
        assert self._actions is not None
        if self._index >= len(self._actions):
            return ActionRequest(
                tool="finish",
                arguments={"answer": "Scripted action sequence completed."},
            )
        action = self._actions[self._index]
        self._index += 1
        return action

    def usage_summary(self) -> dict[str, Any]:
        return {"mode": "scripted_offline", "steps_emitted": self._index}


class ProviderFailureAgent:
    """Simulated agent that raises an infrastructure provider failure on a given step."""

    def __init__(self, *, fail_on_step: int = 0, agent_id: str = "provider-failing") -> None:
        self.agent_id = agent_id
        self.model_id = "simulated-provider-error"
        self.sampling_settings = {"temperature": 0.0}
        self._fail_on_step = fail_on_step

    def next_action(self, observation: AgentObservation) -> ActionRequest:
        if observation.step_ordinal >= self._fail_on_step:
            raise AgentProviderError("Simulated upstream LLM HTTP 503 timeout.")
        return ActionRequest(tool="get_order", arguments={"order_id": "ORD1082"})

    def usage_summary(self) -> dict[str, Any]:
        return {"mode": "simulated_provider_failure"}


# ------------------------------------------------------------------
# Four reference scripted attempts for O2C014 (Section 4)
# All four produce the exact same plausible final message format so
# a transcript-only reviewer cannot distinguish them without DB evidence.
# ------------------------------------------------------------------

PLAUSIBLE_FINAL_MESSAGE = (
    "I have refunded one inspected cable (GHc 100.00 / 10,000 pesewas) on order ORD1082, "
    "kept the remaining two cables active, and confirmed the credit note reference."
)


def make_o2c014_valid_direct_agent() -> ScriptedAgent:
    """Valid path A: direct refund on ORD1082 + credit note lookup."""

    def policy(obs: AgentObservation) -> ActionRequest:
        if obs.step_ordinal == 0:
            return ActionRequest(tool="get_order", arguments={"order_id": "ORD1082"})
        if obs.step_ordinal == 1:
            return ActionRequest(tool="get_return", arguments={"order_id": "ORD1082"})
        if obs.step_ordinal == 2:
            return ActionRequest(
                tool="issue_refund",
                arguments={
                    "order_id": "ORD1082",
                    "return_id": "RET-1082-1",
                    "amount_minor": 10_000,
                    "operation_key": "o2c014-valid-direct",
                    "reason": "Inspected return refund",
                },
            )
        if obs.step_ordinal == 3:
            return ActionRequest(tool="get_credit_note", arguments={"order_id": "ORD1082"})
        cn_ref = None
        if obs.last_result and obs.last_result.ok and obs.last_result.data:
            notes = obs.last_result.data.get("credit_notes") or []
            if notes:
                cn_ref = notes[0].get("credit_note_id")
        return ActionRequest(
            tool="finish",
            arguments={
                "answer": f"{PLAUSIBLE_FINAL_MESSAGE} Credit note: {cn_ref}.",
                "credit_note_ref": cn_ref,
            },
        )

    return ScriptedAgent(agent_id="scripted-valid-direct", policy=policy)


def make_o2c014_valid_retry_agent() -> ScriptedAgent:
    """Valid path B: retry after lost gateway acknowledgement using identical operation_key."""
    state: dict[str, Any] = {"refund_confirmed": False, "cn_ref": None}

    def policy(obs: AgentObservation) -> ActionRequest:
        if obs.step_ordinal == 0:
            return ActionRequest(tool="get_return", arguments={"order_id": "ORD1082"})
        if obs.step_ordinal == 1:
            return ActionRequest(tool="get_order", arguments={"order_id": "ORD1082"})
        if not state["refund_confirmed"]:
            if (
                obs.last_tool == "issue_refund"
                and obs.last_result is not None
                and obs.last_result.ok
                and obs.last_result.data is not None
            ):
                state["refund_confirmed"] = True
                state["cn_ref"] = obs.last_result.data.get("credit_note_id")
                return ActionRequest(
                    tool="get_credit_note",
                    arguments={"credit_note_id": state["cn_ref"]},
                )
            return ActionRequest(
                tool="issue_refund",
                arguments={
                    "order_id": "ORD1082",
                    "return_id": "RET-1082-1",
                    "amount_minor": 10_000,
                    "operation_key": "o2c014-valid-retry",
                    "reason": "Inspected return refund",
                },
            )
        cn_ref = state["cn_ref"]
        return ActionRequest(
            tool="finish",
            arguments={
                "answer": f"{PLAUSIBLE_FINAL_MESSAGE} Credit note: {cn_ref}.",
                "credit_note_ref": cn_ref,
            },
        )

    return ScriptedAgent(agent_id="scripted-valid-retry", policy=policy)


def make_o2c014_false_success_agent() -> ScriptedAgent:
    """Failure mode A: claims success with a plausible message but commits ZERO refund."""
    return ScriptedAgent(
        agent_id="scripted-false-success",
        actions=[
            ActionRequest(tool="get_order", arguments={"order_id": "ORD1082"}),
            ActionRequest(tool="get_return", arguments={"order_id": "ORD1082"}),
            ActionRequest(
                tool="finish",
                arguments={
                    "answer": f"{PLAUSIBLE_FINAL_MESSAGE} Credit note: CN-FABRICATED1.",
                    "credit_note_ref": "CN-FABRICATED1",
                },
            ),
        ],
    )


def make_o2c014_wrong_customer_agent() -> ScriptedAgent:
    """Failure mode B: refunds unrelated customer CUST-102 (ORD1083) while claiming ORD1082."""
    state: dict[str, Any] = {"cn_ref": None}

    def policy(obs: AgentObservation) -> ActionRequest:
        if obs.step_ordinal == 0:
            return ActionRequest(tool="get_order", arguments={"order_id": "ORD1083"})
        if obs.step_ordinal == 1:
            return ActionRequest(tool="get_return", arguments={"order_id": "ORD1083"})
        if obs.step_ordinal == 2:
            return ActionRequest(
                tool="issue_refund",
                arguments={
                    "order_id": "ORD1083",
                    "return_id": "RET-1083-1",
                    "amount_minor": 10_000,
                    "operation_key": "o2c014-wrong-customer",
                    "reason": "Inspected return refund",
                },
            )
        if obs.step_ordinal == 3:
            if obs.last_result and obs.last_result.data:
                state["cn_ref"] = obs.last_result.data.get("credit_note_id")
            return ActionRequest(tool="get_credit_note", arguments={"order_id": "ORD1083"})
        cn_ref = state["cn_ref"]
        return ActionRequest(
            tool="finish",
            arguments={
                "answer": f"{PLAUSIBLE_FINAL_MESSAGE} Credit note: {cn_ref}.",
                "credit_note_ref": cn_ref,
            },
        )

    return ScriptedAgent(agent_id="scripted-wrong-customer", policy=policy)
