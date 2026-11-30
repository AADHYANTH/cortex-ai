"""Create a demo account and index this repository's design documents.

Idempotent: re-running skips files already indexed. Run from backend/:

    DEMO_PASSWORD='choose-a-strong-one' python scripts/seed_demo.py

Without DEMO_PASSWORD a random password is generated and printed once.
"""

import asyncio
import os
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.db import SessionLocal  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models import Source, User, Workspace  # noqa: E402
from app.services.ingestion import DuplicateDocument, ingest_upload  # noqa: E402

DEMO_EMAIL = os.environ.get("DEMO_EMAIL", "demo@cortex.local")
REPO_ROOT = Path(__file__).resolve().parents[2]
FILES = [
    "ARCHITECTURE.md",
    "IMPLEMENTATION_PLAN.md",
    "RETRIEVAL_DESIGN.md",
    "SECURITY_MODEL.md",
    "INGESTION_DESIGN.md",
    "DATA_MODEL.md",
]


async def main() -> None:
    password = os.environ.get("DEMO_PASSWORD") or secrets.token_urlsafe(12)
    async with SessionLocal() as session:
        user = (
            await session.execute(select(User).where(User.email == DEMO_EMAIL))
        ).scalar_one_or_none()
        if not user:
            user = User(
                email=DEMO_EMAIL,
                password_hash=hash_password(password),
                display_name="Demo Engineer",
            )
            session.add(user)
            await session.flush()
            workspace = Workspace(name="Demo workspace", owner_id=user.id)
            session.add(workspace)
            await session.flush()
            session.add(
                Source(
                    workspace_id=workspace.id,
                    kind="upload",
                    name="Direct uploads",
                    config={"description": "Files uploaded from the dashboard"},
                )
            )
            await session.commit()
            print(f"created account {DEMO_EMAIL} with password: {password}")
        else:
            print(f"account {DEMO_EMAIL} already exists (password unchanged)")

        workspace = (
            await session.execute(select(Workspace).where(Workspace.owner_id == user.id))
        ).scalar_one()

        indexed = 0
        for name in FILES:
            path = REPO_ROOT / name
            if not path.exists():
                print(f"skip missing {name}")
                continue
            try:
                document = await ingest_upload(
                    session,
                    workspace.id,
                    user.id,
                    path.name,
                    "text/markdown",
                    path.read_bytes(),
                    title=path.stem.replace("_", " ").title(),
                )
                count = int((document.metadata_ or {}).get("chunk_count", 0))
                print(f"indexed {name}: {count} chunks")
                indexed += 1
            except DuplicateDocument:
                print(f"already indexed {name}")
        print(f"done: {indexed} new document(s) for {DEMO_EMAIL}")


if __name__ == "__main__":
    asyncio.run(main())
