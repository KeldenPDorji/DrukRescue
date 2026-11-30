"""Account lockout: after LOCKOUT_MAX_ATTEMPTS wrong passwords, refuse further tries for LOCKOUT_SECONDS.

The gateway already limits login attempts per IP address. This stops the attack that gets around it:
many IP addresses guessing the password of one account.

- An attempt is counted *before* the password is checked, in one conditional UPDATE. So parallel guesses
  can't all slip through before the first failure is recorded. A correct password clears the count.
- Unknown emails are counted exactly like real ones, so a lockout doesn't reveal which accounts exist.
- The counter lives in its own table (not in a column of ``credentials``) because tables are created with
  create_all, which adds missing tables but never alters existing ones.
"""

from __future__ import annotations

import hashlib
import logging
import math
from datetime import timedelta

from sqlalchemy import case, delete, or_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import LoginAttempts
from drukcommon.config import env_int
from drukcommon.timeutil import as_utc, utcnow

log = logging.getLogger("auth.lockout")

MAX_ATTEMPTS = env_int("LOCKOUT_MAX_ATTEMPTS", 5)
LOCKOUT_SECONDS = env_int("LOCKOUT_SECONDS", 900)


def _key(purpose: str, email: str) -> str:
    # Hashed: people sometimes type their password into the email field, and we don't want to store that.
    return hashlib.sha256(f"{purpose}:{email.lower()}".encode()).hexdigest()


def begin_attempt(db: Session, purpose: str, email: str) -> int:
    """Count one attempt. Returns 0 if it may proceed, otherwise the seconds left until the lock ends."""
    key, now = _key(purpose, email), utcnow()
    forget_before, locked_until = now - timedelta(seconds=LOCKOUT_SECONDS), now + timedelta(seconds=LOCKOUT_SECONDS)
    count = case((LoginAttempts.last_attempt_at <= forget_before, 1), else_=LoginAttempts.attempts + 1)
    count_if_unlocked = (
        update(LoginAttempts)
        .where(LoginAttempts.key == key, or_(LoginAttempts.locked_until.is_(None), LoginAttempts.locked_until <= now))
        .values(attempts=count, last_attempt_at=now,
                locked_until=case((count >= MAX_ATTEMPTS, locked_until), else_=None))
        .execution_options(synchronize_session=False)
    )
    for _ in range(3):
        counted = db.execute(count_if_unlocked).rowcount
        db.commit()
        if counted:
            return 0
        row = db.get(LoginAttempts, key, populate_existing=True)
        if row is not None and row.locked_until is not None:
            left = (as_utc(row.locked_until) - now).total_seconds()
            if left > 0:
                log.warning("attempt refused: locked", extra={"purpose": purpose, "seconds_left": math.ceil(left)})
                return math.ceil(left)
        if row is None:
            db.execute(delete(LoginAttempts).where(LoginAttempts.last_attempt_at <= forget_before)
                       .execution_options(synchronize_session=False))  # housekeeping
            db.add(LoginAttempts(key=key, attempts=1, last_attempt_at=now,
                                 locked_until=locked_until if MAX_ATTEMPTS <= 1 else None))
            try:
                db.commit()
                return 0
            except IntegrityError:
                db.rollback()  # another request inserted it first: go round and count on top of it
    return 1  # could not settle the race; ask the client to retry in a second


def clear(db: Session, purpose: str, email: str) -> None:
    db.execute(delete(LoginAttempts).where(LoginAttempts.key == _key(purpose, email))
               .execution_options(synchronize_session=False))
    db.commit()
