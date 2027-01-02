import pytest
from pydantic import ValidationError

from flight_baggage_agent.infrastructure.settings import Settings

ENV_KEYS = [
    "AGENT_ID",
    "AGENT_VERSION",
    "API_HOST",
    "API_PORT",
    "AGENT_HEALTH_URL",
    "REGISTRY_URL",
    "IDENTITY_URL",
    "BROKER_URL",
    "AGENT_SECRET_FILE",
    "AGENT_CREDENTIAL_FILE",
    "LOG_LEVEL",
]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def make(**env):
    # _env_file=None: ignore any developer .env file during tests.
    return Settings(_env_file=None, **env)


def test_defaults_with_only_agent_id():
    settings = make(agent_id="team_2_baggage")

    assert settings.agent_id == "team_2_baggage"
    assert settings.api_host == "127.0.0.1"
    assert settings.api_port == 8010
    assert settings.broker_url is None
    assert settings.agent_secret_file is None
    assert settings.agent_credential_file is None


def test_reads_environment(monkeypatch):
    monkeypatch.setenv("AGENT_ID", "team_2_baggage")
    monkeypatch.setenv("API_PORT", "9000")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("AGENT_CREDENTIAL_FILE", "D:/secrets/agent.credential")

    settings = make()

    assert settings.api_port == 9000
    assert settings.log_level == "DEBUG"
    assert settings.agent_credential_file is not None
    assert settings.agent_credential_file.name == "agent.credential"


def test_empty_optional_values_become_none(monkeypatch):
    monkeypatch.setenv("AGENT_ID", "team_2_baggage")
    monkeypatch.setenv("BROKER_URL", "")
    monkeypatch.setenv("AGENT_SECRET_FILE", "")

    settings = make()

    assert settings.broker_url is None
    assert settings.agent_secret_file is None


def test_agent_id_required():
    with pytest.raises(ValidationError):
        make()


@pytest.mark.parametrize(
    "agent_id",
    ["", "_team", "-team", "team 2", "team.2", "đội_2", "a" * 65],
)
def test_invalid_agent_id_rejected(agent_id):
    with pytest.raises(ValidationError):
        make(agent_id=agent_id)


@pytest.mark.parametrize("field", ["registry_url", "identity_url"])
def test_plain_http_rejected_for_remote_services(field):
    with pytest.raises(ValidationError):
        make(agent_id="team_2_baggage", **{field: "http://103.81.84.102:8080"})


def test_broker_may_use_plain_http():
    # The running Broker has no HTTPS yet. HttpBrokerClient refuses a token there.
    settings = make(agent_id="team_2_baggage", broker_url="http://103.81.84.102:8080")
    assert settings.broker_url.scheme == "http"
