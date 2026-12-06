"""Consolidated information requests and attributed user evidence."""

from __future__ import annotations

import json

from health_research.ids import new_id, utcnow_iso
from health_research.operational.jobs import wake_ready_waiters_tx


class QuestionInbox:
    def __init__(self, db, jobs, catalog, vault, events=None):
        self.db, self.jobs, self.catalog, self.vault, self.events = db, jobs, catalog, vault, events

    def get(self, id):
        row = self.db.query_one("SELECT * FROM information_requests WHERE id = ?", (id,))
        if row is None:
            raise KeyError(id)
        result = dict(row)
        result["gap_refs"] = json.loads(result.pop("gap_refs_json"))
        result["suggested_answers"] = json.loads(result.pop("suggested_answers_json", None) or "[]")
        result["investigation_ids"] = [
            r["investigation_id"]
            for r in self.db.query(
                "SELECT DISTINCT j.investigation_id FROM information_request_waiters w JOIN jobs j ON j.id = w.job_id WHERE w.request_id = ? AND j.investigation_id IS NOT NULL",
                (id,),
            )
        ]
        return result

    def list(self, workspace_id, status="open"):
        rows = self.db.query(
            "SELECT id FROM information_requests WHERE workspace_id = ? AND status = ? ORDER BY created_at, id",
            (workspace_id, status),
        )
        groups = {}
        for row in rows:
            item = self.get(row["id"])
            key = " ".join(item["question"].split()).casefold()
            if key not in groups:
                item["request_ids"] = [item["id"]]
                groups[key] = item
            else:
                group = groups[key]
                group["request_ids"].append(item["id"])
                group["investigation_ids"] = list(
                    dict.fromkeys(group["investigation_ids"] + item["investigation_ids"])
                )
        return list(groups.values())

    def add_observation(self, workspace_id, text, *, author="user", effective_time=None):
        return self._observation(workspace_id, text, author, effective_time, new_id("observation"))

    def _observation(self, workspace_id, text, author, effective_time, key):
        source = self.catalog.upsert_source(workspace_id, "user_observation", "user", key, {"author": author})
        blob = self.vault.put(text.encode("utf-8"), "text/plain")
        return self.catalog.add_version(
            workspace_id=workspace_id,
            source_id=source,
            kind="user_observation",
            raw_blob_sha256=blob,
            media_type="text/plain",
            source_effective_time=effective_time,
        )[0]

    def answer(self, id, text, *, author="user"):
        request = self.get(id)
        if request["status"] != "open":
            raise ValueError("request is not open")
        version = self._observation(request["workspace_id"], text, author, None, f"answer:{id}")
        now = utcnow_iso()
        with self.db.tx() as conn:
            rows = conn.execute(
                "SELECT id, question FROM information_requests WHERE workspace_id = ? AND status = 'open'",
                (request["workspace_id"],),
            ).fetchall()
            normalized = " ".join(request["question"].split()).casefold()
            matching = [
                row["id"] for row in rows if " ".join(row["question"].split()).casefold() == normalized
            ]
            if id not in matching:
                raise ValueError("request is not open")
            waiting = set()
            for request_id in matching:
                waiting.update(
                    r["job_id"]
                    for r in conn.execute(
                        "SELECT w.job_id FROM information_request_waiters w JOIN jobs j ON j.id = w.job_id WHERE w.request_id = ? AND j.status = 'waiting'",
                        (request_id,),
                    )
                )
                conn.execute(
                    "UPDATE information_requests SET status = 'answered', answer_source_version_id = ?, answered_at = ? WHERE id = ?",
                    (version, now, request_id),
                )
            wake_ready_waiters_tx(conn, now)
            resumed = [
                job
                for job in sorted(waiting)
                if conn.execute("SELECT 1 FROM jobs WHERE id = ? AND status = 'queued'", (job,)).fetchone()
            ]
        return self.get(id), version, resumed

    def _change(self, id, status):
        with self.db.tx() as conn:
            row = conn.execute("SELECT status FROM information_requests WHERE id = ?", (id,)).fetchone()
            if row is None:
                raise KeyError(id)
            if row["status"] != "open":
                raise ValueError("request is not open")
            conn.execute("UPDATE information_requests SET status = ? WHERE id = ?", (status, id))
            wake_ready_waiters_tx(conn, utcnow_iso())
        return self.get(id)

    def skip(self, id):
        return self._change(id, "skipped")

    def defer(self, id):
        return self._change(id, "deferred")
