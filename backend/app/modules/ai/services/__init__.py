from app.modules.ai.services.anomalies import scan_anomalies
from app.modules.ai.services.copilot import (
    archive_conversation,
    create_conversation,
    list_conversations,
    list_messages,
    send_message,
    stream_copilot_events,
)
from app.modules.ai.services.forecasting import (
    get_demand_forecasts,
    get_replenishment_recommendations,
)
from app.modules.ai.services.insights import (
    acknowledge_insight,
    apply_insight,
    dismiss_insight,
    get_insight,
    list_insights,
)
from app.modules.ai.services.slotting import analyze_slotting, recommend_putaway_bins
from app.modules.ai.services.summaries import analyze_exception, generate_shift_handover
from app.modules.ai.services.usage import get_ai_usage_summary
from app.modules.ai.services.vision import assess_damage, extract_receiving_doc
from app.modules.ai.services.workforce import (
    get_work_sla_risks,
    recommend_work_order_assignee,
)

__all__ = [
    "acknowledge_insight",
    "analyze_exception",
    "analyze_slotting",
    "apply_insight",
    "archive_conversation",
    "assess_damage",
    "create_conversation",
    "dismiss_insight",
    "extract_receiving_doc",
    "generate_shift_handover",
    "get_ai_usage_summary",
    "get_demand_forecasts",
    "get_insight",
    "get_replenishment_recommendations",
    "get_work_sla_risks",
    "list_conversations",
    "list_insights",
    "list_messages",
    "recommend_putaway_bins",
    "recommend_work_order_assignee",
    "scan_anomalies",
    "send_message",
    "stream_copilot_events",
]
