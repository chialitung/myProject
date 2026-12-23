"""Pure domain exports for workspace context."""

from app.domain_common import (
    STAGE_KEYS,
    STAGE_NAMES,
    check_range,
    confirm_deletions,
    ident,
    label_for,
    nonempty,
    valid_creation,
    valid_date,
)
from app.modules.workspace.domain.deletion import deletion_plan, validate_delete
from app.modules.workspace.domain.validators import (
    STAGE_STATUSES,
    check_tombstone,
    merge_patch,
    validate_module,
    validate_project,
    validate_stage,
    validate_stakeholder,
)

__all__ = [
    "STAGE_KEYS",
    "STAGE_NAMES",
    "STAGE_STATUSES",
    "check_range",
    "check_tombstone",
    "confirm_deletions",
    "deletion_plan",
    "ident",
    "label_for",
    "merge_patch",
    "nonempty",
    "valid_creation",
    "valid_date",
    "validate_delete",
    "validate_module",
    "validate_project",
    "validate_stage",
    "validate_stakeholder",
]
