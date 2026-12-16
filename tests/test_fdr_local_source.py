"""The Telegram FDR model is hermetic; verified observation reads remain separate."""
from types import SimpleNamespace

import pytest

from vortex.fdr_reference import source
from vortex.fdr_reference.config import load


def test_bundled_model_never_fetches_remote_code(monkeypatch):
    def unexpected_request(*args, **kwargs):
        pytest.fail("FDR model loading must not fetch remote code")

    client = SimpleNamespace(request=unexpected_request)
    config = load()["source"]
    first = source.module(client, config)
    second = source.module(client, config)
    assert first is not second  # model globals and adapter state never leak across builds
    assert first.__file__ == str(source.BUNDLED_MODEL)
    assert callable(first.rebuild)
    assert first._vx_norm_team_name("Ipswich") == first._vx_norm_team_name("Ipswich Town")
    assert first.refresh_fpl_core._wc_fh_source_client


def test_bundled_model_wrong_digest_fails_closed_before_import(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Do not import or download fallback code after a bad checksum")

    monkeypatch.setattr(source.importlib.util, "spec_from_file_location", forbidden)
    with pytest.raises(ValueError, match="Bundled VORTEX model checksum mismatch"):
        source.module(SimpleNamespace(request=forbidden), {"vortex_sha256": "0" * 64})


def test_missing_bundled_model_does_not_download_replacement(monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        pytest.fail("Missing checked-in code is a deployment error, not a network fallback")

    monkeypatch.setattr(source, "BUNDLED_MODEL", tmp_path / "missing.py")
    with pytest.raises(FileNotFoundError):
        source.module(SimpleNamespace(request=forbidden), load()["source"])
