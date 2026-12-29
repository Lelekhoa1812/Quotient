import json

from sonic import fish


class _FakeSecrets:
    def __init__(self, raw=None, error=None):
        self.raw = raw
        self.error = error
        self.requested = []

    def get_secret_value(self, SecretId):
        self.requested.append(SecretId)
        if self.error is not None:
            raise self.error
        return {"SecretString": self.raw}


def _patch_secret(monkeypatch, client):
    class _Session:
        def create_client(self, service, region_name=None):
            assert service == "secretsmanager"
            return client

    import botocore.session

    monkeypatch.setattr(botocore.session, "get_session", lambda: _Session())


def _clear_fish_env(monkeypatch):
    for index in range(1, 10):
        monkeypatch.delenv(f"FISH_AUDIO_API_KEY_{index}", raising=False)
    monkeypatch.delenv("FISH_AUDIO_API_KEYS", raising=False)
    monkeypatch.delenv("FISH_SECRET_ARN", raising=False)


def test_fish_keys_load_from_the_secret_named_by_fish_secret_arn(monkeypatch):
    _clear_fish_env(monkeypatch)
    monkeypatch.setenv("FISH_SECRET_ARN", "axion-meeting-staging/fish")
    client = _FakeSecrets(raw=json.dumps({"keys": ["fish-one", " fish-two "]}))
    _patch_secret(monkeypatch, client)
    assert fish.load_keys() == ["fish-one", "fish-two"]
    assert client.requested == ["axion-meeting-staging/fish"]


def test_fish_secret_keys_follow_numbered_environment_keys_without_duplicates(monkeypatch):
    _clear_fish_env(monkeypatch)
    monkeypatch.setenv("FISH_AUDIO_API_KEY_1", "fish-env")
    monkeypatch.setenv("FISH_SECRET_ARN", "axion-meeting-staging/fish")
    _patch_secret(monkeypatch, _FakeSecrets(raw=json.dumps({"keys": ["fish-env", "fish-secret"]})))
    assert fish.load_keys() == ["fish-env", "fish-secret"]


def test_a_failed_fish_secret_read_is_not_configured_and_hides_the_cause(monkeypatch, capsys):
    _clear_fish_env(monkeypatch)
    monkeypatch.setenv("FISH_SECRET_ARN", "axion-meeting-staging/fish")
    _patch_secret(monkeypatch, _FakeSecrets(error=PermissionError("denied for fish-leaked-value")))
    assert fish.load_keys() == []
    assert not fish.available()
    output = capsys.readouterr().out
    assert "fish secret unavailable: PermissionError" in output
    assert "fish-leaked-value" not in output


def test_no_fish_secret_arn_means_no_secret_read(monkeypatch):
    _clear_fish_env(monkeypatch)
    client = _FakeSecrets(raw="{}")
    _patch_secret(monkeypatch, client)
    assert fish.load_keys() == []
    assert client.requested == []
