# gcs_sharded_logger.py
import os, json, threading, time, uuid, gzip
from datetime import datetime, timezone
from queue import Queue, Empty
from google.cloud import storage
from google.api_core.exceptions import TooManyRequests, ServiceUnavailable

class ShardedGCSLogger:
    def __init__(self, bucket_name, prefix="audit_logs",
                 flush_interval=1.0, max_batch=200, max_bytes=256*1024):
        self.bucket_name = bucket_name
        self.prefix = prefix.rstrip("/")
        self.flush_interval = flush_interval
        self.max_batch = max_batch
        self.max_bytes = max_bytes
        self.client = storage.Client()
        self.bucket = self.client.bucket(bucket_name)
        self.q = Queue()
        self._stop = threading.Event()
        self.t = threading.Thread(target=self._worker, daemon=True)
        self.t.start()

    def log(self, workspace_id, event_dict):
        ts = int(time.time()*1000)
        self.q.put((workspace_id, ts, event_dict or {}))

    def _worker(self):
        batch, size, last_flush = [], 0, time.time()
        while not self._stop.is_set():
            timeout = max(0.0, self.flush_interval - (time.time() - last_flush))
            try:
                item = self.q.get(timeout=timeout)
                batch.append(item)
                size += len(json.dumps(item[2], separators=(',', ':'))) + 1
                if len(batch) >= self.max_batch or size >= self.max_bytes:
                    self._flush(batch); batch, size, last_flush = [], 0, time.time()
            except Empty:
                if batch:
                    self._flush(batch); batch, size, last_flush = [], 0, time.time()

    def _flush(self, batch):
        by_ws = {}
        for workspace_id, ts, data in batch:
            by_ws.setdefault(workspace_id, []).append((ts, data))
        now = datetime.now(timezone.utc)
        ymd = now.strftime("%Y%m%d")
        hour = now.strftime("%H")

        for workspace_id, items in by_ws.items():
            name = f"{self.prefix}/{ymd}/{hour}/{workspace_id}/{ymd}T{now.strftime('%H%M')}-{uuid.uuid4().hex}.jsonl.gz"
            lines = []
            for ts, data in items:
                rec = dict(data)
                rec["ts"] = ts
                rec["workspace"] = workspace_id
                lines.append(json.dumps(rec, separators=(',', ':')))
            raw = ("\n".join(lines)).encode("utf-8")
            gz = gzip.compress(raw)

            blob = self.bucket.blob(name)
            delay = 0.2
            for _ in range(5):
                try:
                    blob.upload_from_string(
                        gz,
                        content_type="application/x-ndjson",
                        content_encoding="gzip",
                    )
                    break
                except (TooManyRequests, ServiceUnavailable):
                    time.sleep(delay + (delay * 0.25 * (uuid.uuid4().int % 5)))
                    delay = min(delay * 2, 2.0)

    def stop(self):
        self._stop.set()
        self.t.join(timeout=2)
