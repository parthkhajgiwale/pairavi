"""Create development signing keys in ./keys (git-ignored). Run once:

python scripts/generate_dev_keys.py
"""

from pathlib import Path

from pairavi.common.tokens import generate_keypair

out = Path("keys")
out.mkdir(exist_ok=True)
for name in ("auth", "entitlement"):
    private_pem, public_pem = generate_keypair()
    (out / f"{name}_private.pem").write_bytes(private_pem)
    (out / f"{name}_public.pem").write_bytes(public_pem)
    print(f"wrote keys/{name}_private.pem and keys/{name}_public.pem")
