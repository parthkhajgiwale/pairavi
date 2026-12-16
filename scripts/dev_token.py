"""Mint a DEVELOPMENT sign-in token (stands in for Keycloak until it is set up).

python scripts/dev_token.py --platform
python scripts/dev_token.py --tenant <tenant-uuid> --email admin@chamber.in
"""

import argparse

from pairavi.common.config import get_settings
from pairavi.common.tokens import read_key, sign

p = argparse.ArgumentParser()
p.add_argument("--platform", action="store_true", help="Tanat staff token (no tenant)")
p.add_argument("--tenant", help="tenant id for a chamber user")
p.add_argument("--email", help="user's e-mail (used to match the account on first sign-in)")
p.add_argument("--sub", help="subject id; defaults to dev-<email>")
p.add_argument("--hours", type=float, default=8)
a = p.parse_args()

s = get_settings()
if a.platform:
    claims = {"sub": a.sub or "dev-platform-admin", "role": "platform_admin"}
else:
    if not (a.tenant and a.email):
        p.error("--tenant and --email are required unless --platform")
    claims = {
        "sub": a.sub or f"dev-{a.email}",
        "tenant_id": a.tenant,
        "email": a.email,
        "email_verified": True,
    }
print(
    sign(
        claims,
        read_key(s.auth_private_key_file),
        issuer=s.auth_issuer,
        audience=s.auth_audience,
        ttl_seconds=int(a.hours * 3600),
        algorithm=s.auth_algorithm,
    )
)
