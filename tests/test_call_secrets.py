import stat

import yaml
from scripts import call_secrets, calls_ip


def test_creates_the_secrets_for_calls(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(call_secrets, "OUT", tmp_path)

    assert call_secrets.main() == 0

    key = tmp_path / "livekit_key"
    access = tmp_path / "call_access.yaml"
    name, secret = key.read_text().strip().split(": ")
    registration = yaml.safe_load(access.read_text())
    assert name == "commons"
    assert len({secret, registration["as_token"], registration["hs_token"]}) == 3
    # It claims no accounts of its own.
    assert registration["namespaces"]["users"] == [{"exclusive": False, "regex": ".*"}]
    for path in (key, access):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    printed = capsys.readouterr().out
    assert secret not in printed
    assert registration["as_token"] not in printed


def test_keeps_secrets_that_exist(tmp_path, monkeypatch):
    monkeypatch.setattr(call_secrets, "OUT", tmp_path)
    (tmp_path / "livekit_key").write_text("commons: kept\n")

    assert call_secrets.main() == 0

    assert (tmp_path / "livekit_key").read_text() == "commons: kept\n"
    assert (tmp_path / "call_access.yaml").exists()


def test_a_name_without_an_address_does_not_stop_the_start(monkeypatch, capsys):
    def unknown(host):
        raise OSError

    monkeypatch.setattr(calls_ip.socket, "gethostbyname", unknown)

    assert calls_ip.calls_ip("matrix.example.test") == "127.0.0.1"
    assert "matrix.example.test has no address" in capsys.readouterr().err
