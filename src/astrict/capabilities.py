"""
Astrict Capabilities — Language capability matrix.

Defines what Astrict can reliably detect per language and
caps severity accordingly. This enforces HONESTY about
detection confidence.

Principle: Never BLOCK a build on a detection we're not
confident about.
"""

from __future__ import annotations

from .model import (
    LanguageCapability,
    Severity,
    LANGUAGE_CAPABILITIES,
    CAPABILITY_MAX_SEVERITY,
)


def get_capability(language: str) -> LanguageCapability:
    """Get the detection capability for a language."""
    return LANGUAGE_CAPABILITIES.get(language, LanguageCapability.BASIC)


def get_max_severity(language: str) -> Severity:
    """Get the maximum enforceable severity for a language."""
    cap = get_capability(language)
    return CAPABILITY_MAX_SEVERITY[cap]


def resolve_severity(
    rule_severity: Severity,
    language: str,
) -> tuple[Severity, bool, str]:
    """
    Resolve the effective severity for a rule in a given language.

    Returns:
        (effective_severity, was_capped, reason)
    """
    max_sev = get_max_severity(language)

    if rule_severity.value > max_sev.value:
        reason = (
            f"Severity capped from {rule_severity.name} to {max_sev.name}: "
            f"{language} has {get_capability(language).value} detection confidence. "
            f"Astrict only enforces {max_sev.name} or lower for {language}."
        )
        return max_sev, True, reason

    return rule_severity, False, ""


def is_language_supported(language: str) -> bool:
    """Check if a language has any Astrict support."""
    return language in LANGUAGE_CAPABILITIES


def get_supported_languages() -> dict[str, dict]:
    """Get all supported languages with their capabilities."""
    result = {}
    for lang, cap in LANGUAGE_CAPABILITIES.items():
        max_sev = CAPABILITY_MAX_SEVERITY[cap]
        result[lang] = {
            "capability": cap.value,
            "max_severity": max_sev.name,
            "can_block": max_sev == Severity.BLOCK,
            "description": _CAPABILITY_DESCRIPTIONS.get(cap, ""),
        }
    return result


_CAPABILITY_DESCRIPTIONS: dict[LanguageCapability, str] = {
    LanguageCapability.FULL: (
        "Full AST analysis with high confidence. "
        "Static typing enables reliable detection. Can BLOCK builds."
    ),
    LanguageCapability.PARTIAL: (
        "AST analysis with moderate confidence. "
        "Dynamic typing reduces detection certainty. Max severity: WARN."
    ),
    LanguageCapability.BASIC: (
        "Basic AST analysis, early support. "
        "Detection is best-effort. Max severity: NUDGE."
    ),
}
