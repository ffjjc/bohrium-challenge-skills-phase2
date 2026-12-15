"""Version records, snapshots and rollback."""
from __future__ import annotations

import json
import os
import shutil
import time


def sha_file(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class VersionStore:
    def __init__(self, work_dir):
        self.dir = os.path.join(work_dir, "versions")
        os.makedirs(self.dir, exist_ok=True)
        self.versions = []

    def snapshot(self, label, path, stage, status="candidate", notes=None, extra=None):
        entry = {
            "version_id": "v%03d" % (len(self.versions) + 1),
            "label": label,
            "stage": stage,
            "status": status,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "source": os.path.abspath(path) if path else None,
            "sha256": sha_file(path) if path and os.path.exists(path) else None,
            "bytes": os.path.getsize(path) if path and os.path.exists(path) else None,
            "notes": notes,
            "extra": extra or {},
        }
        if path and os.path.exists(path):
            stored = os.path.join(self.dir, "%s-%s" % (entry["version_id"], os.path.basename(path)))
            shutil.copy2(path, stored)
            entry["stored_copy"] = stored
        self.versions.append(entry)
        return entry

    def last_good(self):
        for v in reversed(self.versions):
            if v.get("status") in ("candidate", "validated"):
                return v
        return None

    def rollback(self, target_path):
        src = self.last_good()
        if not src or not src.get("stored_copy"):
            return {"status": "failed", "reason": "no candidate version to roll back to"}
        os.makedirs(os.path.dirname(os.path.abspath(target_path)), exist_ok=True)
        shutil.copy2(src["stored_copy"], target_path)
        return {"status": "done", "restored_from": src["version_id"], "sha256": sha_file(target_path)}

    def record(self, work_dir, extra=None):
        data = {
            "schema": "scislideguard/version-record/v1",
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "rollback_policy": "each edit is applied to a stored snapshot; the previous validated version is restorable by version_id",
            "versions": self.versions,
            "head": self.versions[-1] if self.versions else None,
            "extra": extra or {},
        }
        path = os.path.join(work_dir, "version-record.json")
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        return path


def append_change_log(path, entries):
    data = {"schema": "scislideguard/change-log/v1", "entries": entries}
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return path
