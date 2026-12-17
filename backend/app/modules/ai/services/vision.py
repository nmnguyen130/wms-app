import json
import time
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import BadRequestError, NotFoundError, ServiceUnavailableError
from app.modules.ai.providers import VisionInput, get_ai_provider
from app.modules.ai.schemas import (
    DamageAssessResponse,
    ExtractedDocLine,
    ReceivingDocExtractResponse,
)
from app.modules.ai.services.guardrails import (
    check_ai_rate_limit,
    check_token_budget,
    log_ai_usage,
)
from app.modules.catalog.models import Product, ProductUom
from app.modules.inbound.models import PurchaseOrder, PurchaseOrderLine
from app.security.rbac import Principal

_ALLOWED_MIME_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg", "image/webp"})


def _validate_upload(file_bytes: bytes, content_type: str | None) -> str:
    mime = (content_type or "").split(";")[0].strip().lower()
    if mime not in _ALLOWED_MIME_TYPES:
        raise BadRequestError(f"Unsupported file type '{mime}'. Allowed: PDF, PNG, JPEG, WEBP.")
    if not file_bytes:
        raise BadRequestError("Uploaded file is empty")
    if len(file_bytes) > settings.AI_MAX_UPLOAD_BYTES:
        raise BadRequestError(f"File exceeds max size of {settings.AI_MAX_UPLOAD_BYTES} bytes")
    return mime


async def extract_receiving_doc(
    db: AsyncSession,
    warehouse_id: int,
    principal: Principal,
    *,
    file_bytes: bytes,
    content_type: str | None,
    purchase_order_id: int | None = None,
) -> ReceivingDocExtractResponse:
    mime = _validate_upload(file_bytes, content_type)
    await check_ai_rate_limit(warehouse_id, principal.id, "vision", settings.AI_RATE_LIMIT_VISION)
    await check_token_budget(warehouse_id)

    provider = get_ai_provider()
    if provider is None:
        await log_ai_usage(
            db,
            warehouse_id=warehouse_id,
            actor_id=principal.id,
            feature="DOCUMENT_OCR",
            provider="disabled",
            model="disabled",
            status="ERROR",
            error_code="PROVIDER_DISABLED",
        )
        raise ServiceUnavailableError(
            "AI vision provider is disabled. Configure AI_PROVIDER and AI_API_KEY to enable OCR."
        )

    po_lines_by_prod: dict[int, PurchaseOrderLine] = {}
    if purchase_order_id is not None:
        po = (
            await db.execute(
                select(PurchaseOrder).where(
                    PurchaseOrder.warehouse_id == warehouse_id,
                    PurchaseOrder.id == purchase_order_id,
                )
            )
        ).scalar_one_or_none()
        if po is None:
            raise NotFoundError(f"Purchase order {purchase_order_id} not found")
        po_lines = (
            (
                await db.execute(
                    select(PurchaseOrderLine).where(
                        PurchaseOrderLine.purchase_order_id == purchase_order_id
                    )
                )
            )
            .scalars()
            .all()
        )
        po_lines_by_prod = {line.product_id: line for line in po_lines}

    prompt = (
        "Extract supplier packing list / delivery note data as JSON with keys: "
        "supplier_name (string|null), document_number (string|null), lines (array of "
        "{raw_sku, raw_barcode, description, qty, lot_number, expiry_date YYYY-MM-DD|null})."
    )
    t0 = time.monotonic()
    resp = await provider.vision(VisionInput(prompt=prompt, mime_type=mime, data=file_bytes))
    latency = int((time.monotonic() - t0) * 1000)

    await log_ai_usage(
        db,
        warehouse_id=warehouse_id,
        actor_id=principal.id,
        feature="DOCUMENT_OCR",
        provider=provider.name,
        model=resp.model,
        status="SUCCESS",
        prompt_tokens=resp.prompt_tokens,
        completion_tokens=resp.completion_tokens,
        latency_ms=latency,
    )

    try:
        parsed: dict[str, Any] = json.loads(resp.content)
    except json.JSONDecodeError:
        parsed = {"lines": []}

    extracted_lines: list[ExtractedDocLine] = []
    warnings: list[str] = []

    for raw in parsed.get("lines") or []:
        raw_sku = raw.get("raw_sku")
        raw_barcode = raw.get("raw_barcode")
        qty = Decimal(str(raw.get("qty") or "0"))
        matched_prod: Product | None = None

        if raw_barcode:
            uom = (
                await db.execute(select(ProductUom).where(ProductUom.barcode == str(raw_barcode)))
            ).scalar_one_or_none()
            if uom is not None:
                matched_prod = await db.get(Product, uom.product_id)
        if matched_prod is None and raw_sku:
            matched_prod = (
                await db.execute(select(Product).where(Product.sku == str(raw_sku)))
            ).scalar_one_or_none()

        po_ordered: Decimal | None = None
        po_remaining: Decimal | None = None
        variance: Decimal | None = None
        if matched_prod is not None and matched_prod.id in po_lines_by_prod:
            po_line = po_lines_by_prod[matched_prod.id]
            po_ordered = po_line.ordered_qty
            po_remaining = max(Decimal("0"), po_line.ordered_qty - po_line.received_qty)
            variance = qty - po_remaining
        elif matched_prod is None:
            warnings.append(f"Unmatched item: sku={raw_sku} barcode={raw_barcode}")

        exp_raw = raw.get("expiry_date")
        exp_date = date.fromisoformat(exp_raw) if exp_raw else None

        extracted_lines.append(
            ExtractedDocLine(
                raw_sku=raw_sku,
                raw_barcode=raw_barcode,
                description=raw.get("description"),
                qty=qty,
                lot_number=raw.get("lot_number"),
                expiry_date=exp_date,
                matched_product_id=matched_prod.id if matched_prod else None,
                matched_sku=matched_prod.sku if matched_prod else None,
                po_ordered_qty=po_ordered,
                po_remaining_qty=po_remaining,
                variance_vs_po=variance,
            )
        )

    return ReceivingDocExtractResponse(
        supplier_name=parsed.get("supplier_name"),
        document_number=parsed.get("document_number"),
        purchase_order_id=purchase_order_id,
        lines=extracted_lines,
        warnings=warnings,
        model=resp.model,
    )


async def assess_damage(
    db: AsyncSession,
    warehouse_id: int,
    principal: Principal,
    *,
    file_bytes: bytes,
    content_type: str | None,
    note: str | None = None,
) -> DamageAssessResponse:
    mime = _validate_upload(file_bytes, content_type)
    await check_ai_rate_limit(warehouse_id, principal.id, "vision", settings.AI_RATE_LIMIT_VISION)
    await check_token_budget(warehouse_id)

    provider = get_ai_provider()
    if provider is None:
        await log_ai_usage(
            db,
            warehouse_id=warehouse_id,
            actor_id=principal.id,
            feature="DAMAGE_VISION",
            provider="disabled",
            model="disabled",
            status="ERROR",
            error_code="PROVIDER_DISABLED",
        )
        raise ServiceUnavailableError(
            "AI vision provider is disabled. "
            "Configure AI_PROVIDER and AI_API_KEY to enable damage vision."
        )

    prompt = (
        "Inspect this warehouse goods/carton image and return JSON with keys: "
        "damage_severity (MINOR|MODERATE|SEVERE), "
        "suggested_disposition (QC_HOLD|QUARANTINE|SCRAP), "
        "draft_description (concise string), confidence_score (0..1)."
    )
    if note:
        prompt += f" Operator note: {note}"

    t0 = time.monotonic()
    resp = await provider.vision(VisionInput(prompt=prompt, mime_type=mime, data=file_bytes))
    latency = int((time.monotonic() - t0) * 1000)

    await log_ai_usage(
        db,
        warehouse_id=warehouse_id,
        actor_id=principal.id,
        feature="DAMAGE_VISION",
        provider=provider.name,
        model=resp.model,
        status="SUCCESS",
        prompt_tokens=resp.prompt_tokens,
        completion_tokens=resp.completion_tokens,
        latency_ms=latency,
    )

    try:
        parsed = json.loads(resp.content)
    except json.JSONDecodeError:
        parsed = {}

    return DamageAssessResponse(
        damage_severity=parsed.get("damage_severity", "MODERATE"),
        suggested_disposition=parsed.get("suggested_disposition", "QC_HOLD"),
        draft_description=str(
            parsed.get("draft_description") or "Visible packaging/product damage observed."
        ),
        confidence_score=float(parsed.get("confidence_score") or 0.8),
        model=resp.model,
    )
