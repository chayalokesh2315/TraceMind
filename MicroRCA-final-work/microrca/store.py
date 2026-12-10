"""Incident history in SQLite (stdlib): automatic incidents and their events survive restarts."""
import io, json, os, sqlite3, threading

import numpy as np

ARRAYS = ("metrics", "logs", "traces", "api", "A")
META = ("names", "t0", "root", "roots", "fault", "fault_inferred", "hint", "missing", "bucket_s", "time", "errors", "telemetry_status", "telemetry_window")


class Store:
    def __init__(self, path):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.db, self.lock = sqlite3.connect(path, check_same_thread=False), threading.Lock()
        self.db.execute("CREATE TABLE IF NOT EXISTS incidents (id TEXT PRIMARY KEY, arrays BLOB, meta TEXT, event TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS meta (id TEXT PRIMARY KEY, status TEXT, note TEXT, updated REAL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS feedback (id TEXT PRIMARY KEY, verdict TEXT, actual TEXT, comment TEXT, updated REAL)")
        self.db.commit()

    def set_meta(self, inc_id, status, note, when):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES (?,?,?,?)", (inc_id, status, note, when))
            self.db.commit()

    def set_feedback(self, inc_id, verdict, actual, comment, when):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO feedback VALUES (?,?,?,?,?)", (inc_id, verdict, actual, comment, when))
            self.db.commit()

    def load_meta(self):
        with self.lock:
            m = {r[0]: {"status": r[1], "note": r[2], "updated": r[3]} for r in self.db.execute("SELECT * FROM meta")}
            f = {r[0]: {"verdict": r[1], "actual": r[2], "comment": r[3], "updated": r[4]} for r in self.db.execute("SELECT * FROM feedback")}
        return m, f

    def close(self):
        with self.lock:
            self.db.close()

    def save(self, inc_id, inc, event):
        buf = io.BytesIO()
        np.savez_compressed(buf, **{k: inc[k] for k in ARRAYS if k in inc})
        meta = {k: (inc.get(k).tolist() if hasattr(inc.get(k), "tolist") else inc.get(k)) for k in META if k in inc}
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO incidents VALUES (?,?,?,?)",
                            (inc_id, buf.getvalue(), json.dumps(meta), json.dumps(event)))
            self.db.commit()

    def load_all(self):
        with self.lock:
            rows = self.db.execute("SELECT id, arrays, meta, event FROM incidents ORDER BY id").fetchall()
        out = []
        for inc_id, blob, meta, event in rows:
            z = np.load(io.BytesIO(blob))
            inc = {k: z[k] for k in ARRAYS if k in z.files}
            inc.update(json.loads(meta))
            out.append((inc_id, inc, json.loads(event)))
        return out
