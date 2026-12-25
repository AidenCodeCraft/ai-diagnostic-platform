"""Resolve an actual configured model/provider target through the unified router."""

from __future__ import annotations

from typing import Any, Optional, Tuple

from app.services.knowledge.provider_registry import (
    ProviderRegistry,
    resolve_user_chat_model,
)


def resolve_model_target(
    model: Optional[str] = None,
    provider: Any = None,
) -> Tuple[str, str, Any]:
    """Return ``(provider_label, model_label, provider_instance)``.

    The requested model is validated through ``resolve_user_chat_model`` so
    auxiliary calls (title/proactive/analysis usage attribution) never silently
    pick a hard-coded mock/deepseek target. When a provider instance from the
    main answer is supplied, it is reused instead of resolving a second time.
    """
    requested = str(model or "").strip() or None
    if provider is None:
        resolved_model = resolve_user_chat_model(requested)
        provider = ProviderRegistry().get_provider(resolved_model)
    else:
        resolved_model = requested or str(getattr(provider, "model", "") or "").strip() or None
        resolved_model = resolve_user_chat_model(resolved_model)

    provider_label = str(getattr(provider, "name", "") or resolved_model or "unknown")
    model_label = str(getattr(provider, "model", "") or resolved_model or provider_label)
    return provider_label, model_label, provider
