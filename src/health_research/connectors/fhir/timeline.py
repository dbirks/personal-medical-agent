from __future__ import annotations

import json

from health_research.domain.common import Page


class Timeline:
    def __init__(self, db):
        self.db = db

    def _page(
        self,
        table,
        workspace_id,
        *,
        code=None,
        text=None,
        start=None,
        end=None,
        include_superseded=False,
        cursor=None,
        limit=100,
        kinds=None,
    ):
        if limit < 1:
            raise ValueError("limit must be positive")
        sql = f"SELECT * FROM {table} WHERE workspace_id=?"
        params = [workspace_id]
        if not include_superseded:
            sql += " AND superseded=0"
        if code:
            sql += " AND code=?"
            params.append(code)
        if text:
            sql += " AND (display LIKE ? OR code LIKE ?)"
            params.extend([f"%{text}%", f"%{text}%"])
        if start:
            sql += " AND COALESCE(effective_end,effective_start)>=?"
            params.append(start)
        if end:
            sql += " AND effective_start<=?"
            params.append(end)
        if cursor:
            sql += " AND id>?"
            params.append(cursor)
        if kinds is not None:
            if not kinds:
                return Page[dict](items=[])
            sql += f" AND kind IN ({','.join('?' for _ in kinds)})"
            params.extend(kinds)
        sql += " ORDER BY id LIMIT ?"
        params.append(limit + 1)
        rows = [dict(r) for r in self.db.query(sql, tuple(params))]
        return Page[dict](
            items=rows[:limit], next_cursor=rows[limit - 1]["id"] if len(rows) > limit else None
        )

    def observations(
        self,
        workspace_id,
        *,
        code=None,
        text=None,
        start=None,
        end=None,
        include_superseded=False,
        cursor=None,
        limit=100,
    ):
        return self._page(
            "normalized_observations",
            workspace_id,
            code=code,
            text=text,
            start=start,
            end=end,
            include_superseded=include_superseded,
            cursor=cursor,
            limit=limit,
        )

    def events(
        self,
        workspace_id,
        kinds=None,
        *,
        code=None,
        text=None,
        start=None,
        end=None,
        include_superseded=False,
        cursor=None,
        limit=100,
    ):
        return self._page(
            "clinical_events",
            workspace_id,
            code=code,
            text=text,
            start=start,
            end=end,
            include_superseded=include_superseded,
            cursor=cursor,
            limit=limit,
            kinds=kinds,
        )

    def coverage(self, workspace_id):
        runs = self.db.query(
            "SELECT * FROM import_runs WHERE workspace_id=? AND rowid IN (SELECT MAX(rowid) FROM import_runs WHERE workspace_id=? GROUP BY namespace) ORDER BY namespace",
            (workspace_id, workspace_id),
        )
        return [
            {
                "namespace": r["namespace"],
                "import_run_id": r["id"],
                "status": r["status"],
                "finished_at": r["finished_at"],
                "types": [
                    {
                        "resource_type": c["resource_type"],
                        "status": c["status"],
                        "count": c["count"],
                        "pages": c["pages"],
                        "errors": _errors_text(c["errors_json"]),
                    }
                    for c in self.db.query(
                        "SELECT * FROM coverage WHERE import_run_id=? ORDER BY resource_type", (r["id"],)
                    )
                ],
            }
            for r in runs
        ]

    def resource_history(self, resource_index_id):
        return [
            dict(r)
            for r in self.db.query(
                "SELECT * FROM resource_versions WHERE resource_index_id=? ORDER BY created_at, rowid",
                (resource_index_id,),
            )
        ]

    def documents(self, workspace_id):
        return [
            dict(r)
            for r in self.db.query(
                "SELECT * FROM documents WHERE workspace_id=? ORDER BY created_at, rowid", (workspace_id,)
            )
        ]


def _errors_text(errors_json: str | None) -> str | None:
    """Coverage errors as display text (``None`` when there were none), matching the UI contract."""
    if not errors_json:
        return None
    try:
        errors = json.loads(errors_json)
    except ValueError:
        return errors_json
    if isinstance(errors, list):
        return "; ".join(str(e) for e in errors) or None
    return str(errors) or None
