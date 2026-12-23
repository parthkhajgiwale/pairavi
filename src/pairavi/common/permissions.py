"""Default role/permission matrix (BRD section 4). Per-tenant configuration is FR-ADM-03 (R2)."""

ROLES = ("chamber_admin", "advocate", "clerk", "typist", "client")

_A, _ADV, _CLK, _TYP = "chamber_admin", "advocate", "clerk", "typist"

CAPABILITIES: dict[str, frozenset[str]] = {
    "manage_users": frozenset({_A}),  # users, office profile, letterhead, office code
    "ai_settings": frozenset({_A}),
    "audit_view": frozenset({_A}),
    "usage_view": frozenset({_A}),
    "cases_view": frozenset({_A, _ADV, _CLK, _TYP}),  # typist needs the case to attach a draft
    "cases_write": frozenset({_A, _ADV, _CLK}),
    "diary_view": frozenset({_A, _ADV, _CLK, _TYP}),
    "diary_edit": frozenset({_A, _ADV, _CLK}),
    "drafting_write": frozenset({_A, _ADV, _TYP}),  # typist: draft only
    "drafting_finalise": frozenset({_A, _ADV}),
    "records_write": frozenset({_A, _ADV, _CLK, _TYP}),
    "nazir_view": frozenset({_A, _ADV, _CLK}),
    "nazir_edit": frozenset({_A, _ADV}),
    "fees_view": frozenset({_A, _ADV}),  # clerk "only if the admin allows" - added with fees
}


def can(role: str, capability: str) -> bool:
    return role in CAPABILITIES.get(capability, frozenset())


def capabilities_for(role: str) -> list[str]:
    return sorted(c for c, roles in CAPABILITIES.items() if role in roles)
