import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
import requests

from tira import tira_cli
from tira.rest_api_client import Client
from tira.tira_client import InvalidApiKeyError, ServerNotReachableError
from tira.token_info import token_as_json, token_as_text

SECRET = "secret-key-that-must-not-be-printed"


class Response:
    def __init__(self, status_code, body=None):
        self.status_code = status_code
        self.body = body

    def json(self):
        return self.body


def token(**attributes):
    now = datetime.now(timezone.utc)
    return {
        "name": "CI of webis",
        "scopes": ["datasets:read", "tasks:read"],
        "groups": ["tira_org_webis"],
        "limitedTo": ["tasks/ir-benchmarks"],
        "current": True,
        "createdAt": (now - timedelta(days=1)).isoformat(),
        "expiresAt": (now + timedelta(days=90, hours=1)).isoformat(),
        "owner": "jdoe",
        **attributes,
    }


def answer(attributes):
    return Response(200, {"data": {"type": "tokens", "id": "7", "attributes": attributes}})


@pytest.fixture
def cache(tmp_path):
    return str(tmp_path)


def stored_key(cache):
    return json.load(open(f"{cache}/.tira-settings.json"))["api_key"]


def test_the_api_is_api_tira_io_and_the_key_is_a_bearer_token(cache):
    client = Client(api_key=SECRET, tira_cache_dir=cache)

    assert "https://api.tira.io" == client.base_url
    assert {"Authorization": f"Bearer {SECRET}"} == client.authentication_headers()
    assert {} == Client(api_key="no-api-key", tira_cache_dir=cache).authentication_headers()


def test_the_old_web_address_in_the_settings_means_the_api(cache):
    with open(f"{cache}/.tira-settings.json", "w") as f:
        json.dump({"base_url": "https://www.tira.io/"}, f)

    assert "https://api.tira.io" == Client(tira_cache_dir=cache).base_url


def test_the_server_tells_about_the_key(cache):
    client = Client(api_key=SECRET, tira_cache_dir=cache)

    with patch("requests.get", return_value=answer(token())) as get:
        details = client.current_token()

    assert ("7", "jdoe", "CI of webis") == (details["id"], details["owner"], details["name"])
    assert "https://api.tira.io/v1/tokens/current" == get.call_args.args[0]
    assert f"Bearer {SECRET}" == get.call_args.kwargs["headers"]["Authorization"]


def test_a_key_is_valid_if_the_server_knows_it(cache):
    client = Client(api_key=SECRET, tira_cache_dir=cache)

    with patch("requests.get", return_value=answer(token())):
        assert client.api_key_is_valid()

    assert "jdoe" == client.api_user_name


def test_a_key_that_the_server_does_not_accept_is_invalid(cache):
    client = Client(api_key=SECRET, tira_cache_dir=cache)

    with patch("requests.get", return_value=Response(401)):
        assert not client.api_key_is_valid()
        with pytest.raises(ValueError):
            client.fail_if_api_key_is_invalid()


def test_an_unreachable_server_does_not_make_a_key_invalid(cache):
    client = Client(api_key=SECRET, tira_cache_dir=cache)

    for failure in [{"side_effect": requests.ConnectionError("offline")}, {"return_value": Response(503)}]:
        with patch("requests.get", **failure):
            assert not client.api_key_is_valid()
            assert "could not be checked" in client.api_key_problem_message()
            assert SECRET not in client.api_key_problem_message()
            with pytest.raises(ServerNotReachableError):
                client.fail_if_api_key_is_invalid()

    with patch("requests.get", return_value=Response(401)):
        assert not client.api_key_is_valid()
        assert "tira-cli login" in client.api_key_problem_message()


def test_without_a_key_the_server_is_not_asked(cache):
    client = Client(api_key="no-api-key", tira_cache_dir=cache)

    with patch("requests.get") as get, pytest.raises(InvalidApiKeyError, match="tira-cli login|api-keys"):
        client.current_token()

    get.assert_not_called()


def test_login_stores_only_a_key_that_the_server_accepts(cache):
    client = Client(api_key="no-api-key", tira_cache_dir=cache)

    with patch("requests.get", return_value=Response(401)), pytest.raises(InvalidApiKeyError) as error:
        client.login(SECRET)

    assert SECRET not in str(error.value)
    assert "no-api-key" == client.api_key

    with patch("requests.get", return_value=answer(token())):
        details = client.login(SECRET)

    assert "jdoe" == details["owner"]
    assert SECRET == stored_key(cache)


def run_login(cache, response=None, *args, error=None):
    with patch.dict("os.environ", {"TIRA_CACHE_DIR": cache}), patch("sys.argv", ["tira-cli", "login", *args]), patch(
        "requests.get", return_value=response, side_effect=error
    ):
        return tira_cli.main()


def test_login_with_a_key_shows_what_is_registered(cache, capsys):
    assert 0 == run_login(cache, answer(token()), "--token", SECRET)

    output = capsys.readouterr().out
    assert SECRET not in output
    for expected in [
        "https://api.tira.io",
        "jdoe",
        '"CI of webis" (valid)',
        "Read datasets, Read tasks",
        "tira_org_webis",
        "tasks/ir-benchmarks",
        "in 90 days",
    ]:
        assert expected in output
    assert "Warning" not in output
    assert SECRET == stored_key(cache)


def test_login_without_a_key_describes_the_stored_key(cache, capsys):
    with open(f"{cache}/.tira-settings.json", "w") as f:
        json.dump({"api_key": SECRET}, f)

    assert 0 == run_login(cache, answer(token(scopes=["*"], groups=None, limitedTo=None)))

    output = capsys.readouterr().out
    assert "Everything (a login session)" in output
    assert "all of the user" in output
    assert "Limited to:   nothing" in output


def test_login_says_what_is_wrong_and_keeps_the_stored_key(cache, capsys):
    with open(f"{cache}/.tira-settings.json", "w") as f:
        json.dump({"api_key": "old-key"}, f)

    assert 1 == run_login(cache, Response(401), "--token", SECRET)

    captured = capsys.readouterr()
    assert "invalid, expired, or was revoked" in captured.err
    assert SECRET not in captured.out + captured.err
    assert "old-key" == stored_key(cache)


def test_login_without_any_key_says_how_to_get_one(cache, capsys):
    assert 1 == run_login(cache, Response(401))

    assert "api-keys" in capsys.readouterr().err


def test_login_does_not_call_a_key_invalid_if_the_server_is_unreachable(cache, capsys):
    assert 2 == run_login(cache, None, "--token", SECRET, error=requests.ConnectionError("down"))

    assert "did not answer" in capsys.readouterr().err


def test_login_prints_json_for_scripts(cache, capsys):
    assert 0 == run_login(cache, answer(token()), "--token", SECRET, "--json")

    printed = json.loads(capsys.readouterr().out)
    assert (True, "jdoe", ["datasets:read", "tasks:read"]) == (printed["valid"], printed["owner"], printed["scopes"])
    assert 90 * 86400 < printed["expiresInSeconds"] < 91 * 86400

    assert 1 == run_login(cache, Response(401), "--token", SECRET, "--json")
    assert not json.loads(capsys.readouterr().out)["valid"]


def test_a_key_that_expires_soon_is_flagged():
    now = datetime.now(timezone.utc)

    soon = token_as_text("https://api.tira.io", token(expiresAt=(now + timedelta(days=2, minutes=1)).isoformat()), now)
    short = token_as_text("https://api.tira.io", token(expiresAt=(now + timedelta(seconds=30)).isoformat()), now)

    assert "in 2 days" in soon and "Warning" in soon
    assert "less than a minute" in short and "Warning" in short
    assert "expiresInSeconds" in token_as_json("https://api.tira.io", token(), now)


@pytest.mark.parametrize("status", [401, 403, 405])
def test_a_refused_download_fails_once_with_a_clear_message(cache, status):
    client = Client(api_key=SECRET, tira_cache_dir=cache)

    with patch("requests.get", return_value=MagicMock(status_code=status, headers={})) as get, patch(
        "tira.rest_api_client.redirects"
    ) as redirects:
        client.get_dataset = lambda _: None
        redirects.return_value = {"urls": ["https://api.tira.io/data-download/test/input-/d.zip"]}
        with pytest.raises(PermissionError, match=f"HTTP {status}"):
            client.download_dataset(None, "d")

    assert 1 == get.call_count


def test_the_download_command_prints_the_refusal_and_fails(cache, capsys):
    error = PermissionError("No access to the dataset (HTTP 405).")

    with patch.dict("os.environ", {"TIRA_CACHE_DIR": cache}), patch(
        "sys.argv", ["tira-cli", "download", "--dataset", "d"]
    ), patch.object(Client, "download_dataset", side_effect=error):
        assert 1 == tira_cli.main()

    assert "No access to the dataset (HTTP 405)." in capsys.readouterr().err
