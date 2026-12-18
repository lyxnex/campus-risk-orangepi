"""Read existing radar evidence and associate by configured location and UTC capture time."""
from datetime import datetime, timezone
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3

VERDICTS = ('待复核', '日常活动', '疑似风险', '无法判断')
SITE = re.compile(r'site-([1-9][0-9]{0,3})')


def radar_metadata(row):
    evidence = row['capture']
    site = row.get('site_id') or evidence.get('site_id')
    site_match = SITE.fullmatch(site) if isinstance(site, str) else None
    return dict(site_id=site if site_match else None,
                site_name='现场采集点'+site_match[1] if site_match else None,
                decision=row.get('decision') or evidence.get('decision') or 'legacy_candidate',
                received_utc=row.get('received'), replay_sample=evidence.get('replay_sample'))


def utc(value):
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed.astimezone(timezone.utc) if parsed.utcoffset() is not None else None
    except (AttributeError, TypeError, ValueError):
        return None


class Bimodal:
    def __init__(self, center):
        self.center = center
        self.config = center.config.get('multimodal', {})
        default = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'CampusRisk/RadarReview/review.sqlite3'
        self.db = (center.config_dir / self.config.get('radar_db', str(default))).resolve()

    def connection(self, write=False):
        # mode=rw never creates a new empty database when the source is unavailable.
        con = sqlite3.connect(self.db.as_uri() + ('?mode=rw' if write else '?mode=ro'), uri=True, timeout=3)
        con.row_factory = sqlite3.Row
        return con

    def snapshot(self):
        try:
            with closing(self.connection()) as con:
                rows = [dict(row) for row in con.execute('SELECT * FROM events ORDER BY received DESC')]
            for row in rows:
                row['capture'] = json.loads(row['evidence'])
                del row['evidence']
            return rows, None
        except (OSError, sqlite3.Error, ValueError, KeyError):
            return [], '雷达数据暂不可用；语音证据仍可独立查看和复核。'

    def location(self, modality, device):
        item = self.config.get('locations', {}).get(modality, {}).get(device, {})
        if not isinstance(item, dict) or not item.get('room_id'):
            return None
        return (item['room_id'], item.get('zone_id'))

    def match(self, audio, radar):
        if radar['capture'].get('replay_sample'):
            return None
        a_location = self.location('audio', audio['device_id'])
        if a_location is None or a_location != self.location('radar', radar['device']):
            return None
        metadata = radar_metadata(radar)
        locations = self.config.get('locations', {})
        audio_site = locations.get('audio', {}).get(audio['device_id'], {}).get('site_id')
        radar_site = locations.get('radar', {}).get(radar['device'], {}).get('site_id')
        sites = {site for site in (audio_site, radar_site, metadata['site_id']) if site}
        if len(sites) > 1:
            return None
        a0, a1 = utc(audio.get('capture_start_utc')), utc(audio.get('capture_end_utc'))
        evidence = radar['capture']
        start, end = evidence.get('capture_start_utc'), evidence.get('capture_end_utc')
        if start is not None or end is not None:
            b0, b1 = utc(start), utc(end)
            if b0 is None or b1 is None or b1 <= b0:
                return None
        else:
            b0 = b1 = utc(evidence.get('observed_utc'))
        if a0 is None or a1 is None or b0 is None or a1 <= a0:
            return None
        qualities = (audio.get('timestamp_quality'), evidence.get('timestamp_quality'))
        if any(any(word in str(q).lower() for word in ('unsynced', 'unsynchronized', 'invalid', '未同步')) for q in qualities):
            return None
        overlap = (min(a1, b1) - max(a0, b0)).total_seconds()
        gap = max(0, (b0-a1).total_seconds(), (a0-b1).total_seconds())
        if gap > float(self.config.get('nearby_seconds', 2)):
            return None
        trusted = self.config.get('trusted_timestamp_qualities', [])
        formal = bool(self.config.get('formal_labels_enabled', False) and overlap > 0
                      and all(isinstance(q, str) and q in trusted for q in qualities))
        label = '双模态同段触发' if formal else '疑似同段 · 时间待核'
        if metadata['decision'] == 'model_disagreement':
            label += ' · 雷达待复核'
        return dict(radar_id=radar['id'], device_id=radar['device'],
                    audio_device=audio['device_id'], audio_id=audio['event_id'],
                    kind='confirmed' if formal else 'approximate',
                    label=label,
                    audio_start=a0.isoformat(), audio_end=a1.isoformat(),
                    radar_start=b0.isoformat(), radar_end=b1.isoformat(),
                    overlap_seconds=max(0, overlap), gap_seconds=gap)

    def matches(self, audio, rows):
        found = {}
        for row in rows:
            match = self.match(audio, row)
            if match:
                found[row['id']] = match
        return list(found.values())

    def annotate(self, data):
        rows, error = self.snapshot()
        for audio in data['events']:
            audio['radar_links'] = self.matches(audio, rows)
            if utc(audio.get('capture_start_utc')) is None or utc(audio.get('capture_end_utc')) is None:
                audio['association_note'] = '时间待核：采集时间无效，未计算关联。'
        data['association_status'] = error or ('关联已启用' if self.config.get('locations') else '监测区域尚未配置，暂不关联两路证据。')
        return data

    def audio(self, device, event):
        p = self.center.event_dir(device, event)
        audio = json.loads((p/'event.json').read_text(encoding='utf-8'))
        rows, error = self.snapshot()
        return dict(links=self.matches(audio, rows), status=error)

    def radar_events(self, site_id=None):
        if site_id is not None and not SITE.fullmatch(site_id):
            raise ValueError('Invalid radar collection site')
        rows, error = self.snapshot()
        public = []
        for row in rows:
            metadata = radar_metadata(row)
            if site_id is None or metadata['site_id'] == site_id:
                public.append(dict({key: row[key] for key in
                                    ('id', 'device', 'observed', 'rad', 'xrf', 'verdict', 'reviewed')},
                                   **metadata))
        return dict(events=public[:200], total=len(public), status=error)

    def radar_event(self, event_id):
        if not re.fullmatch('[a-f0-9]{64}', event_id):
            raise ValueError('Invalid radar event ID')
        rows, error = self.snapshot()
        if error:
            raise OSError(error)
        row = next((r for r in rows if r['id'] == event_id), None)
        if row is None:
            raise FileNotFoundError('Radar event not found')
        # Search full audio history, independently of the current 200-row display limit.
        links = []
        for audio in self.center.list_events(limit=None)['events']:
            link = self.match(audio, row)
            if link:
                links.append(link)
        return dict(row['capture'], **radar_metadata(row), verdict=row['verdict'],
                    reviewed=row['reviewed'], audio_links=links)

    def review(self, item):
        if not isinstance(item, dict):
            raise ValueError('Invalid radar review')
        event_id, verdict = item.get('event_id'), item.get('verdict')
        if not isinstance(event_id, str) or not re.fullmatch('[a-f0-9]{64}', event_id) or verdict not in VERDICTS:
            raise ValueError('Invalid radar review')
        from contextlib import closing
        with closing(self.connection(write=True)) as con, con:
            cursor = con.execute('UPDATE events SET verdict=?, reviewed=? WHERE id=?',
                                 (verdict, datetime.now(timezone.utc).isoformat(), event_id))
            if not cursor.rowcount:
                raise FileNotFoundError('Radar event not found')
        return dict(saved=True, verdict=verdict)
