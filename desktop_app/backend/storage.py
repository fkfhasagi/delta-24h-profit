# -*- coding: utf-8 -*-
"""
Isolated atomic JSON persistence for the standalone Desktop App.
Accepts an explicit data_dir so frozen EXE stores data cleanly in %LOCALAPPDATA%\Delta24HProfit
while never mixing with the original web project or bundling personal cache.
"""

import copy
import json
import os
import threading
import time
from datetime import datetime


DEFAULT_SETTINGS = {
    "cnyPerMillion": 10.0,
    "autoSyncEnabled": True,
    "autoSyncSec": 60,
    "theme": "dark",
    "showExactHaf": False,
}

PEAK_MAP_IDS = {"3931", "3932"}
PEAK_GAME_RULES = {16}


def _is_excluded_record(rec):
    if not isinstance(rec, dict):
        return True
    if str(rec.get("mapId") or "") in PEAK_MAP_IDS:
        return True
    try:
        if rec.get("gameRule") is not None and int(rec.get("gameRule")) in PEAK_GAME_RULES:
            return True
    except (TypeError, ValueError):
        pass
    text = f"{rec.get('map') or ''} {rec.get('diff') or ''}"
    return "巅峰赛" in text


def default_db():
    return {
        "version": 3,
        "updatedAt": int(time.time() * 1000),
        "settings": copy.deepcopy(DEFAULT_SETTINGS),
        "records": [],
    }


class DataStore:
    def __init__(self, data_dir):
        self.data_dir = os.path.abspath(data_dir)
        self.backup_dir = os.path.join(self.data_dir, "backups")
        self.db_path = os.path.join(self.data_dir, "delta_24h_profit.json")
        self.lock = threading.RLock()
        os.makedirs(self.backup_dir, exist_ok=True)
        self._db = default_db()
        self._load()

    def _normalize(self, raw):
        base = default_db()
        if not isinstance(raw, dict):
            return base
        s = copy.deepcopy(DEFAULT_SETTINGS)
        if isinstance(raw.get("settings"), dict):
            s.update(raw["settings"])
        base["settings"] = s
        if isinstance(raw.get("records"), list):
            base["records"] = [r for r in raw["records"] if not _is_excluded_record(r)]
        base["updatedAt"] = int(raw.get("updatedAt") or int(time.time() * 1000))
        return base

    def _load(self):
        with self.lock:
            if not os.path.exists(self.db_path):
                self._save_unlocked()
                return
            try:
                with open(self.db_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                raw_cnt = len(raw.get("records") or []) if isinstance(raw, dict) else 0
                self._db = self._normalize(raw)
                if len(self._db["records"]) != raw_cnt:
                    self._save_unlocked()
            except Exception:
                self._db = default_db()
                self._save_unlocked()

    def _save_unlocked(self):
        self._db["updatedAt"] = int(time.time() * 1000)
        payload = json.dumps(self._db, ensure_ascii=False, indent=2)
        tmp = self.db_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(payload)
        os.replace(tmp, self.db_path)
        self._maybe_daily_backup_unlocked(payload)

    def _maybe_daily_backup_unlocked(self, payload):
        today = datetime.now().strftime("%Y-%m-%d")
        target = os.path.join(self.backup_dir, f"backup-{today}.json")
        should_write = not os.path.exists(target)
        if not should_write and len(self._db.get("records") or []) > 0:
            try:
                if os.path.getsize(target) < 400:
                    should_write = True
            except OSError:
                pass
        if should_write:
            try:
                with open(target, "w", encoding="utf-8") as f:
                    f.write(payload)
                files = sorted(
                    f for f in os.listdir(self.backup_dir)
                    if f.startswith("backup-") and f.endswith(".json")
                )
                while len(files) > 14:
                    old = files.pop(0)
                    try:
                        os.remove(os.path.join(self.backup_dir, old))
                    except OSError:
                        pass
            except OSError:
                pass

    def get_db(self):
        with self.lock:
            return copy.deepcopy(self._db)

    def replace_db(self, new_data):
        with self.lock:
            self._db = self._normalize(new_data)
            self._save_unlocked()
            return copy.deepcopy(self._db)

    def merge_official_records(self, incoming_records):
        with self.lock:
            by_id = {
                r["id"]: r for r in self._db["records"]
                if isinstance(r, dict) and r.get("id") and not _is_excluded_record(r)
            }
            added = 0
            updated = 0
            for rec in incoming_records:
                if _is_excluded_record(rec):
                    continue
                rid = rec.get("id")
                if not rid:
                    continue
                old = by_id.get(rid)
                if old:
                    if old.get("manualEdited"):
                        continue
                    by_id[rid] = rec
                    updated += 1
                else:
                    by_id[rid] = rec
                    added += 1

            merged = sorted(by_id.values(), key=lambda x: x.get("t", 0))
            self._db["records"] = merged
            self._save_unlocked()
            return {
                "records": copy.deepcopy(merged),
                "added": added,
                "updated": updated,
                "total": len(merged),
            }
