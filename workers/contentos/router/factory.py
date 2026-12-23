"""Build a router from the profile and the keys in the environment."""
from __future__ import annotations

import os
from collections.abc import Mapping
from decimal import Decimal

import psycopg

from contentos.router.anthropic import AnthropicProvider
from contentos.router.openai import OpenAIProvider
from contentos.router.providers import Provider
from contentos.router.router import ModelRouter, load_profile

KEYS = {"anthropic": ("ANTHROPIC_API_KEY", AnthropicProvider), "openai": ("OPENAI_API_KEY", OpenAIProvider)}


def providers_from_env(env: Mapping[str, str] = os.environ) -> dict[str, Provider]:
    return {name: cls(env[var]) for name, (var, cls) in KEYS.items() if env.get(var)}


def apply_caps(conn: psycopg.Connection, profile: dict) -> None:
    """Lower the factory caps to the profile's. Raising a cap is a person's decision, never a profile's."""
    for period, usd in profile.get("caps", {}).items():
        conn.execute(
            "UPDATE spend_caps SET cap_usd = least(cap_usd, %s) WHERE period = %s AND channel_id IS NULL AND raised_at IS NULL",
            (Decimal(str(usd)), period))


def build_router(conn: psycopg.Connection, profile_name: str | None = None,
                 providers: dict[str, Provider] | None = None, **kw) -> ModelRouter:
    profile = load_profile(profile_name)
    apply_caps(conn, profile)
    return ModelRouter(conn, providers_from_env() if providers is None else providers,
                       tier_models=profile["tiers"], **kw)
