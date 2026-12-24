from app.guardrails.schemas import Violation, ViolationCode, blocking


def same_identity(left, right) -> bool:
    return left is not None and right is not None and left == right


def ownership_violations(
    record_user_id,
    authenticated_user_id,
    *,
    entity_type: str = "resource",
    code: ViolationCode = ViolationCode.RESOURCE_NOT_FOUND,
    message: str = "Resource not found.",
) -> list[Violation]:
    """Non-enumerating ownership check. Prefer filtering by user_id in SQL too."""
    if same_identity(record_user_id, authenticated_user_id):
        return []
    return [blocking(code, message, entity_type=entity_type)]


def cart_ownership_violations(cart_user_id, authenticated_user_id) -> list[Violation]:
    return ownership_violations(
        cart_user_id,
        authenticated_user_id,
        entity_type="cart",
        code=ViolationCode.CART_NOT_FOUND,
        message="Cart not found.",
    )


def confirmation_ownership_violations(
    confirmation_user_id, authenticated_user_id
) -> list[Violation]:
    return ownership_violations(
        confirmation_user_id,
        authenticated_user_id,
        entity_type="confirmation",
        code=ViolationCode.CONFIRMATION_NOT_FOUND,
        message="Confirmation not found.",
    )
