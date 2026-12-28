from unittest.mock import Mock, patch
from uuid import uuid4

import pytest

from app.core.config import Settings
from app.services.observability import Observer, client_for, span


def test_disabled():
    assert client_for(Settings()) is None


def test_workspace_endpoint():
    endpoint = "https://aws.api.smith.langchain.com"
    with patch("app.services.observability.Client") as sdk:
        settings = Settings(
            langsmith_endpoint=endpoint, langsmith_tracing=True, langsmith_api_key="fixture"
        )
        assert client_for(settings) is sdk.return_value
        assert sdk.call_args.kwargs["api_url"] == endpoint
    with pytest.raises(ValueError):
        Settings(langsmith_endpoint="https://untrusted.invalid")


@pytest.mark.parametrize("fail", [False, True])
def test_private_tree(fail):
    db, client = Mock(), Mock()
    observer = Observer(db, Settings(), client)
    run = uuid4()

    def execute():
        with observer.operation(run, "workflow", "private"):
            with span("detail_agent"):
                if fail:
                    raise TimeoutError("private postgres://token")

    if fail:
        with pytest.raises(TimeoutError):
            execute()
    else:
        execute()
    first, second = client.create_run.call_args_list
    assert first.kwargs["id"] == second.kwargs["parent_run_id"]
    assert bool(first.kwargs.get("error")) == fail
    assert first.kwargs["inputs"]["workflow_run_id"] == str(run)
    assert "private" not in str(client.create_run.call_args_list)
    assert "private" not in str(db.workflow_traces.insert_one.call_args)


def test_outage():
    db, client = Mock(), Mock()
    client.create_run.side_effect = RuntimeError("private")
    with Observer(db, Settings(), client).operation(uuid4(), "workflow"):
        pass
    assert db.workflow_traces.insert_one.call_args.args[0]["submitted_run"] is None
