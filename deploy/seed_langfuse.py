"""Seed the self-hosted Langfuse (v2) with a demo org/project/user/API key.

Why: the ``langfuse/langfuse:2`` image has no reliable env-based bootstrap in
this deployment, so we insert the rows directly. Hashing mirrors the server's
``createApiKey`` implementation (verified against the compiled bundle):

- hashed_secret_key       = bcrypt(secret, rounds=11)
- fast_hashed_secret_key  = sha256(secret + hex(sha256(SALT)))
- display_secret_key      = secret[:6] + "..." + secret[-4:]

The SALT must match ``SALT`` in docker-compose.yml (it peppers the fast hash).

Usage:
    conda run -n flowpilot python deploy/seed_langfuse.py
Idempotent: exits early when the API key already exists.
"""

import asyncio
import hashlib
import uuid

import asyncpg
import bcrypt

DB_URL = "postgresql://flowpilot:flowpilot@127.0.0.1:5432/langfuse"
SALT = "4144fa8621c1fccedf290e4a2fa51bf8b93e42360076c578"

ORG_NAME = "flowpilot"
PROJECT_NAME = "flowpilot-demo"
PUBLIC_KEY = "pk-lf-flowpilot-demo"
SECRET_KEY = "sk-lf-flowpilot-demo-0000000000000000"
USER_EMAIL = "demo@flowpilot.local"
USER_NAME = "flowpilot-demo"
USER_PASSWORD = "FlowpilotDemo123"


def _bcrypt(text: str) -> str:
    # $2a$ prefix to match bcryptjs output exactly.
    return bcrypt.hashpw(text.encode(), bcrypt.gensalt(rounds=11, prefix=b"2a")).decode()


def _fast_hash(secret: str, salt: str) -> str:
    inner = hashlib.sha256(salt.encode()).hexdigest()
    return hashlib.sha256((secret + inner).encode()).hexdigest()


async def main() -> None:
    conn = await asyncpg.connect(DB_URL)
    try:
        existing = await conn.fetchval(
            "SELECT id FROM api_keys WHERE public_key = $1", PUBLIC_KEY
        )
        if existing:
            print("langfuse already seeded")
            return

        org_id = str(uuid.uuid4())
        project_id = str(uuid.uuid4())
        user_id = str(uuid.uuid4())

        async with conn.transaction():
            await conn.execute(
                "INSERT INTO organizations (id, name) VALUES ($1, $2)", org_id, ORG_NAME
            )
            await conn.execute(
                "INSERT INTO projects (id, org_id, name) VALUES ($1, $2, $3)",
                project_id,
                org_id,
                PROJECT_NAME,
            )
            await conn.execute(
                """INSERT INTO users (id, name, email, password, admin)
                   VALUES ($1, $2, $3, $4, FALSE)""",
                user_id,
                USER_NAME,
                USER_EMAIL,
                _bcrypt(USER_PASSWORD),
            )
            org_membership_id = str(uuid.uuid4())
            await conn.execute(
                """INSERT INTO organization_memberships (id, org_id, user_id, role)
                   VALUES ($1, $2, $3, 'OWNER')""",
                org_membership_id,
                org_id,
                user_id,
            )
            await conn.execute(
                """INSERT INTO project_memberships
                   (project_id, user_id, org_membership_id, role)
                   VALUES ($1, $2, $3, 'ADMIN')""",
                project_id,
                user_id,
                org_membership_id,
            )
            await conn.execute(
                """INSERT INTO api_keys
                   (id, public_key, hashed_secret_key, display_secret_key,
                    fast_hashed_secret_key, project_id, note)
                   VALUES ($1, $2, $3, $4, $5, $6, 'seeded by deploy/seed_langfuse.py')""",
                str(uuid.uuid4()),
                PUBLIC_KEY,
                _bcrypt(SECRET_KEY),
                SECRET_KEY[:6] + "..." + SECRET_KEY[-4:],
                _fast_hash(SECRET_KEY, SALT),
                project_id,
            )
        print(f"seeded org={ORG_NAME} project={PROJECT_NAME} user={USER_EMAIL}")
        print(f"api key pair: {PUBLIC_KEY} / {SECRET_KEY}")
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
