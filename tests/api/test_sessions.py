"""Motivation vs Logic

Motivation: On Lambda each request can reach a different instance, so the instance that answered `initialize` may never
see `notifications/initialized`.
Logic: Open a session without sending the notification, which is what that instance sees, and call a method.
"""

from __future__ import annotations

from starlette.testclient import TestClient

from quotient import PROTOCOL_VERSION
from quotient.app import create_app
from quotient.worker.memory import MemoryPort

from conftest import base_headers


def _list_tools_before_the_notification(client) -> dict:
    headers = base_headers()
    opened = client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": PROTOCOL_VERSION, "clientInfo": {"name": "quotient-contract", "version": "0.0.0"}, "capabilities": {}}},
    )
    headers["MCP-Session-Id"] = opened.headers["mcp-session-id"]
    headers["MCP-Protocol-Version"] = PROTOCOL_VERSION
    return client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).json()


def test_a_single_server_waits_for_the_initialized_notification(monkeypatch):
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
    with TestClient(create_app(auth_bypass=True, port=MemoryPort())) as client:
        body = _list_tools_before_the_notification(client)
    assert body["error"]["message"] == "Server session is not initialized"


def test_a_lambda_instance_answers_when_the_notification_went_to_another(monkeypatch):
    with TestClient(create_app(auth_bypass=True, port=MemoryPort())) as client:
        monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "axion-meeting-staging-api")
        body = _list_tools_before_the_notification(client)
    assert body["result"]["tools"]
