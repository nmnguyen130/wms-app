import json
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.main import create_app
from app.modules.ai.providers.base import LLMMessage, LLMResponse, ToolCall, ToolSpec, VisionInput
from app.modules.ai.providers.registry import clear_ai_provider_override, set_ai_provider_override
from app.modules.ai.services.copilot_tools import allowed_tool_specs
from app.security.rbac import Principal, WarehouseRole
from app.security.tokens import create_access_token


class _DummyScalarResult:
    def __init__(self, value=None, rows=None):
        self._value = value
        self._rows = rows or []

    def scalar_one_or_none(self):
        return self._value

    def scalar_one(self):
        return self._value if self._value is not None else 0

    def scalars(self):
        return self

    def all(self):
        return self._rows


class _FakeAIDB:
    def __init__(self) -> None:
        self.added: list[object] = []
        self._seq = 1
        self.execute_queue: list[_DummyScalarResult] = []

    def add(self, obj: object) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = self._seq  # type: ignore[attr-defined]
            self._seq += 1
        if getattr(obj, "created_at", None) is None:
            obj.created_at = datetime.now(UTC)  # type: ignore[attr-defined]
        if hasattr(obj, "updated_at") and getattr(obj, "updated_at", None) is None:
            obj.updated_at = datetime.now(UTC)  # type: ignore[attr-defined]
        self.added.append(obj)

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None

    async def get(self, _model, _pk):
        return None

    async def execute(self, _stmt):
        if self.execute_queue:
            return self.execute_queue.pop(0)
        return _DummyScalarResult(None, [])


class _MockLLMProvider:
    name = "mock_llm"

    def __init__(self) -> None:
        self.calls = 0

    async def complete(
        self,
        messages: list[LLMMessage],
        *,
        tools: list[ToolSpec] | None = None,
        max_tokens: int = 2048,
        temperature: float = 0.2,
        json_mode: bool = False,
    ) -> LLMResponse:
        self.calls += 1
        if self.calls == 1 and tools:
            return LLMResponse(
                content="",
                model="mock-1",
                provider=self.name,
                tool_calls=[
                    ToolCall(id="tc-1", name="get_open_exceptions", arguments={"limit": 5})
                ],
                prompt_tokens=50,
                completion_tokens=20,
            )
        return LLMResponse(
            content="There are currently 0 open exceptions.",
            model="mock-1",
            provider=self.name,
            prompt_tokens=80,
            completion_tokens=15,
        )

    async def stream(self, messages, *, max_tokens=2048, temperature=0.2):
        yield "mock"

    async def vision(self, request: VisionInput) -> LLMResponse:
        if "damage" in request.prompt.lower():
            return LLMResponse(
                content=json.dumps(
                    {
                        "damage_severity": "SEVERE",
                        "suggested_disposition": "QUARANTINE",
                        "draft_description": "Crushed corner on carton.",
                        "confidence_score": 0.91,
                    }
                ),
                model="mock-vision-1",
                provider=self.name,
                prompt_tokens=120,
                completion_tokens=30,
            )
        return LLMResponse(
            content=json.dumps(
                {
                    "supplier_name": "Acme Supply",
                    "document_number": "DN-99",
                    "lines": [
                        {
                            "raw_sku": "SKU-001",
                            "raw_barcode": None,
                            "description": "Widget",
                            "qty": 10,
                            "lot_number": "LOT-1",
                            "expiry_date": None,
                        }
                    ],
                }
            ),
            model="mock-vision-1",
            provider=self.name,
            prompt_tokens=150,
            completion_tokens=40,
        )


def _make_client(
    fake_db: _FakeAIDB,
    roles: frozenset[WarehouseRole] = frozenset({WarehouseRole.WAREHOUSE_MANAGER}),
    warehouse_id: int = 1,
) -> tuple[AsyncClient, dict[str, str]]:
    principal = Principal(id=10, warehouse_roles={warehouse_id: roles})

    async def _resolver(_db, _payload):
        return principal

    app = create_app(principal_resolver=_resolver)

    async def _override_db() -> AsyncGenerator[_FakeAIDB]:
        yield fake_db

    app.dependency_overrides[get_db] = _override_db
    issued = create_access_token(10, 1)
    headers = {"Authorization": f"Bearer {issued.token}"}
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    return client, headers


def test_copilot_tools_respect_rbac() -> None:
    viewer = Principal(id=2, warehouse_roles={1: frozenset({WarehouseRole.VIEWER})})
    driver = Principal(id=3, warehouse_roles={1: frozenset({WarehouseRole.DRIVER})})
    viewer_tools = {t.name for t in allowed_tool_specs(viewer, 1)}
    assert "get_stock_summary" in viewer_tools
    assert "get_demand_forecast" in viewer_tools
    assert allowed_tool_specs(driver, 2) == []


async def test_disabled_provider_fallbacks_and_vision_503() -> None:
    set_ai_provider_override(None, active=True)
    try:
        db = _FakeAIDB()
        now = datetime.now(UTC)
        exc_obj = SimpleNamespace(
            id=5,
            warehouse_id=1,
            code="EXC-0005",
            exception_type="LOCATION_EMPTY",
            description="Bin empty during pick",
            expected_qty=Decimal("10"),
            actual_qty=Decimal("0"),
        )
        conv_obj = SimpleNamespace(id=1, warehouse_id=1, user_id=10, title="Chat", status="ACTIVE")
        db.execute_queue = [
            _DummyScalarResult(exc_obj),
            _DummyScalarResult(None, []),
            _DummyScalarResult(conv_obj),
            _DummyScalarResult(None, []),
        ]

        client, headers = _make_client(db)
        async with client:
            r1 = await client.post("/api/v1/warehouses/1/ai/exceptions/5/analyze", headers=headers)
            assert r1.status_code == 200
            assert r1.json()["fallback_mode"] is True
            assert r1.json()["suggested_resolution_type"] == "RECOUNT"

            r2 = await client.post(
                "/api/v1/warehouses/1/ai/copilot/conversations/1/messages",
                headers=headers,
                json={"content": "Show open exceptions", "stream": False},
            )
            assert r2.status_code == 200
            assert r2.json()["fallback_mode"] is True
            assert "disabled" in r2.json()["assistant_message"]["content"].lower()

            r3 = await client.post(
                "/api/v1/warehouses/1/ai/reports/shift-handover",
                headers=headers,
                json={
                    "from_at": (now - timedelta(hours=8)).isoformat(),
                    "to_at": now.isoformat(),
                },
            )
            assert r3.status_code == 200
            assert r3.json()["fallback_mode"] is True

            r4 = await client.post(
                "/api/v1/warehouses/1/ai/vision/assess-damage",
                headers=headers,
                files={"file": ("damage.png", b"fakepngbytes", "image/png")},
            )
            assert r4.status_code == 503

            r5 = await client.post(
                "/api/v1/warehouses/1/ai/vision/assess-damage",
                headers=headers,
                files={"file": ("bad.txt", b"hello", "text/plain")},
            )
            assert r5.status_code == 400
    finally:
        clear_ai_provider_override()


async def test_mocked_llm_copilot_tool_loop_sse_and_vision() -> None:
    mock_provider = _MockLLMProvider()
    set_ai_provider_override(mock_provider, active=True)
    try:
        db = _FakeAIDB()
        conv_obj = SimpleNamespace(id=1, warehouse_id=1, user_id=10, title="Chat", status="ACTIVE")
        db.execute_queue = [
            _DummyScalarResult(conv_obj),
            _DummyScalarResult(None, []),
            _DummyScalarResult(None, []),
        ]
        client, headers = _make_client(db)
        async with client:
            r_sse = await client.post(
                "/api/v1/warehouses/1/ai/copilot/conversations/1/messages",
                headers=headers,
                json={"content": "Any open exceptions?", "stream": True},
            )
            assert r_sse.status_code == 200
            assert "text/event-stream" in r_sse.headers["content-type"]
            assert "event: tool_call" in r_sse.text
            assert "event: token" in r_sse.text
            assert "event: done" in r_sse.text

            r_dmg = await client.post(
                "/api/v1/warehouses/1/ai/vision/assess-damage",
                headers=headers,
                files={"file": ("box.jpg", b"jpegbytes", "image/jpeg")},
                data={"note": "wet corner"},
            )
            assert r_dmg.status_code == 200
            assert r_dmg.json()["damage_severity"] == "SEVERE"
            assert r_dmg.json()["suggested_disposition"] == "QUARANTINE"

            r_cross = await client.get("/api/v1/warehouses/2/ai/insights", headers=headers)
            assert r_cross.status_code == 403
    finally:
        clear_ai_provider_override()


async def test_token_budget_exceeded_returns_429() -> None:
    db = _FakeAIDB()
    conv_obj = SimpleNamespace(id=1, warehouse_id=1, user_id=10, title="Chat", status="ACTIVE")
    db.execute_queue = [_DummyScalarResult(conv_obj)]
    client, headers = _make_client(db)
    with patch(
        "app.modules.ai.services.guardrails.get_daily_tokens_used",
        new=AsyncMock(return_value=999_999_999),
    ):
        async with client:
            resp = await client.post(
                "/api/v1/warehouses/1/ai/copilot/conversations/1/messages",
                headers=headers,
                json={"content": "hello", "stream": False},
            )
            assert resp.status_code == 429
