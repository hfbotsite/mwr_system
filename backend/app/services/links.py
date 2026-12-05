"""Share-link code generation (D-015).

Pure utilities shared by the API layer and other services; the API module
(`app.api.v1.links`) re-exports them. Kept in the service layer so services
never import from the API layer (modular-monolith layering).
"""

import secrets

CODE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
CODE_LENGTH = 10


def generate_share_link_code() -> str:
    """Short unambiguous alphabet string; the caller retries on a
    unique-constraint collision."""
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
