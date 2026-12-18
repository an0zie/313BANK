"""Audit trail: who did what, and when."""
import json


def audit(conn, action, entity_type, entity_id=None, actor_id=None, ip=None, metadata=None):
    conn.execute(
        "INSERT INTO audit_events (actor_id, action, entity_type, entity_id, ip, metadata) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (actor_id, action, entity_type, str(entity_id) if entity_id else None, ip,
         json.dumps(metadata) if metadata else None),
    )
