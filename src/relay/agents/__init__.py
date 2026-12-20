"""Relay agent implementations (scripted, fault simulation, and optional providers)."""

from relay.agents.provider import OpenAICompatibleProviderAgent, external_providers_enabled
from relay.agents.scripted import (
    PLAUSIBLE_FINAL_MESSAGE,
    ProviderFailureAgent,
    ScriptedAgent,
    make_o2c014_false_success_agent,
    make_o2c014_valid_direct_agent,
    make_o2c014_valid_retry_agent,
    make_o2c014_wrong_customer_agent,
)

__all__ = [
    "OpenAICompatibleProviderAgent",
    "PLAUSIBLE_FINAL_MESSAGE",
    "ProviderFailureAgent",
    "ScriptedAgent",
    "external_providers_enabled",
    "make_o2c014_false_success_agent",
    "make_o2c014_valid_direct_agent",
    "make_o2c014_valid_retry_agent",
    "make_o2c014_wrong_customer_agent",
]
