from __future__ import annotations

from sqlalchemy import select, update

from fincrime.audit.log import record, verify_chain
from fincrime.db.models import AuditLog


def test_hash_chain_detects_tampering(db):
    for i in range(3):
        record(
            db,
            actor_type="agent",
            actor_id="investigator",
            on_behalf_of="USR-003",
            action="tool_call",
            tool="get_transactions",
            params={"i": i},
            outcome="success",
        )
    assert verify_chain(db) == (True, None)
    target = db.scalars(select(AuditLog).order_by(AuditLog.audit_id.desc()).offset(1).limit(1)).first()
    db.execute(update(AuditLog).where(AuditLog.audit_id == target.audit_id).values(outcome="denied"))
    db.commit()
    ok, bad = verify_chain(db)
    assert not ok and bad == target.audit_id
    db.execute(update(AuditLog).where(AuditLog.audit_id == target.audit_id).values(outcome="success"))
    db.commit()
    assert verify_chain(db) == (True, None)
