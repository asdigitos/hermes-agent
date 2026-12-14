"""Regression test for the downstream gateway provider override.

Downstream delta (see docs/downstream-deltas.md): the managed gateway service
sets ``HERMES_INFERENCE_PROVIDER`` and the gateway runtime resolver must forward
it as ``requested=`` into shared provider resolution, so the operator override
survives.

(Upstream v1.0.3 moved ``model.max_tokens`` handling out of the gateway runtime
resolver entirely, so the former max_tokens propagation tests no longer apply and
were removed with this sync.)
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

    def fake_resolve_runtime_provider(*, requested=None, **_kwargs):
        seen["requested"] = requested
        return {
            "provider": requested,
            "requested_provider": requested,
            "api_key": "test-key",
            "base_url": "https://example.invalid/v1",
            "api_mode": "chat_completions",
            "command": None,
            "args": [],
            "credential_pool": None,
        }

    monkeypatch.setattr(
        "hermes_cli.runtime_provider.resolve_runtime_provider",
        fake_resolve_runtime_provider,
    )

    kw = grun._resolve_runtime_agent_kwargs()

    assert seen["requested"] == "service-provider"
    assert kw["provider"] == "service-provider"
