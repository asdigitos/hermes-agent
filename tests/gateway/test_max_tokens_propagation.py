"""Downstream gateway runtime-resolution delta tests.

Covers the fork's operator override: the managed gateway honors
``HERMES_INFERENCE_PROVIDER`` by forwarding it as ``requested=`` to the shared
``resolve_runtime_with_fallback`` resolver. See docs/downstream-deltas.md
("Gateway runtime-provider routing").

Note: the previous ``model.max_tokens`` propagation assertions were dropped in
the v1.0.8 release sync — upstream deliberately removed global max_tokens
propagation from the gateway runtime (see tests/gateway/test_output_caps_removed.py),
which supersedes that downstream behavior.
"""

import importlib
import sys
import textwrap

import pytest


@pytest.fixture
def isolated_home(tmp_path, monkeypatch):
    """Isolated HERMES_HOME with a writable config.yaml and a clean module cache.

    These tests deliberately re-import ``hermes_cli`` / ``gateway`` so each
    config write is read fresh. To avoid leaking that purge into sibling test
    files in the same worker (which breaks their import-time mocks), we snapshot
    the affected modules and restore them on teardown.
    """
    hermes_home = tmp_path / ".hermes"
    hermes_home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    monkeypatch.delenv("HERMES_MAX_TOKENS", raising=False)

    _saved = {
        k: v
        for k, v in sys.modules.items()
        if k.startswith(("hermes_cli", "gateway"))
    }

    def write_cfg(body: str) -> None:
        (hermes_home / "config.yaml").write_text(textwrap.dedent(body))

    def fresh_gateway():
        for mod in list(sys.modules.keys()):
            if mod.startswith(("hermes_cli", "gateway")):
                del sys.modules[mod]
        return importlib.import_module("gateway.run")

    try:
        yield write_cfg, fresh_gateway
    finally:
        # Drop anything we (re)imported, then restore the pre-test snapshot so
        # the next test file sees the module objects it was loaded with.
        for k in list(sys.modules.keys()):
            if k.startswith(("hermes_cli", "gateway")):
                del sys.modules[k]
        sys.modules.update(_saved)


def test_inference_provider_env_override_is_forwarded(isolated_home, monkeypatch):
    """The managed gateway provider override reaches runtime resolution."""
    write_cfg, fresh_gateway = isolated_home
    write_cfg(
        """
        model:
          default: test-model
          provider: configured-provider
        """
    )
    monkeypatch.setenv("HERMES_INFERENCE_PROVIDER", "service-provider")
    grun = fresh_gateway()

    seen = {}

    def fake_resolve_runtime_with_fallback(config=None, *, requested=None, **_kwargs):
        seen["requested"] = requested
        runtime = {
            "provider": requested,
            "requested_provider": requested,
            "api_key": "test-key",
            "base_url": "https://example.invalid/v1",
            "api_mode": "chat_completions",
            "command": None,
            "args": [],
            "credential_pool": None,
        }
        return runtime, None

    monkeypatch.setattr(
        "hermes_cli.runtime_provider.resolve_runtime_with_fallback",
        fake_resolve_runtime_with_fallback,
        raising=False,
    )

    kw = grun._resolve_runtime_agent_kwargs()

    assert seen["requested"] == "service-provider"
    assert kw["provider"] == "service-provider"
