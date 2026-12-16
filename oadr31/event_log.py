import os, json, hashlib, logging
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler

LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs', 'events')
LOG_FILE = os.path.join(LOG_DIR, 'events.jsonl')


class EventLog:
    """JSON Lines log of everything received from the VTN and what was done with it.
    One record per line: {"ts": <local ISO time>, "kind": ..., ...}. Never raises."""

    def __init__(self):
        self.last_hash = None
        self.logger = None
        try:
            os.makedirs(LOG_DIR, exist_ok=True)
            self.logger = logging.getLogger('oadr3.events')
            self.logger.setLevel(logging.INFO)
            self.logger.propagate = False
            if not self.logger.handlers:
                handler = RotatingFileHandler(LOG_FILE, maxBytes=20 * 1024 * 1024, backupCount=5)
                handler.setFormatter(logging.Formatter('%(message)s'))
                self.logger.addHandler(handler)
        except Exception:
            self.logger = None

    def write(self, kind: str, **fields):
        if not self.logger:
            return
        try:
            record = {'ts': datetime.now(timezone.utc).astimezone().isoformat(), 'kind': kind}
            record.update(fields)
            self.logger.info(json.dumps(record, default=str, separators=(',', ':')))
        except Exception:
            pass

    def vtn_events(self, events, **fields):
        """Raw events exactly as returned by the VTN. Written only when they change between polls."""
        try:
            raw = json.loads(json.dumps(list(events) if events else [], default=str))
            digest = hashlib.sha1(json.dumps(raw, sort_keys=True).encode()).hexdigest()
            if digest == self.last_hash:
                return
            self.last_hash = digest
            self.write('vtn_events', hash=digest, count=len(raw), events=raw, **fields)
        except Exception:
            pass

    def segment(self, segment, **fields):
        """One time-series segment as delivered by the scheduler (a start, an end, or None)."""
        try:
            if not segment:
                self.write('segment', phase='none', **fields)
                return
            self.write('segment',
                       phase='end' if segment.isEnded() else 'start',
                       payloadType=segment.getPayloadType(),
                       values=segment.getValues(),
                       units=segment.units,
                       currency=segment.currency,
                       start=f'{segment.getStartTime()}Z',
                       end=f'{segment.getEndTime()}Z',
                       duration=segment.getDuration(),
                       **fields)
        except Exception:
            pass


EVENT_LOG = EventLog()
