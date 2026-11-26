import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from datetime import datetime, timedelta
from modules.youtube_analyzer import local_upload_schedule as scheduler


class CalendarTests(unittest.TestCase):
    def test_facebook_dispatch_keeps_page_and_never_calls_youtube(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(scheduler, 'store', return_value=Path(folder)):
            task_id = 'a' * 64
            state = {'status': 'scheduled', 'platform': 'facebook', 'account_id': 'fb_account',
                     'page_id': 'page123', 'due_at': (datetime.now().astimezone() - timedelta(minutes=1)).isoformat(),
                     'videos': [{'video': 'test.mp4', 'title': 'Test'}]}
            scheduler._write_json_atomic(Path(folder) / (task_id + '.json'), state)
            with patch('modules.facebook.facebook_platform.publish_video', return_value={'video_id': 'fb_video'}) as facebook, patch.object(scheduler, 'executer_lot_upload') as youtube:
                scheduler.tick()
                facebook.assert_called_once_with('fb_account', 'test.mp4', 'Test', '', expected_page_id='page123')
                youtube.assert_not_called()
                self.assertEqual(scheduler.tasks()[0]['status'], 'completed')

    def test_facebook_page_change_blocks_upload(self):
        from modules.facebook import facebook_platform as fb
        with patch.object(fb, '_load', return_value={'accounts': {'test': {'page': {'id': 'other', 'access_token': 'fake'}}}}), patch.object(fb.requests, 'post') as post:
            with self.assertRaises(ValueError):
                fb.publish_video('test', 'test.mp4', 'Test', expected_page_id='original')
            post.assert_not_called()

    def test_distribution(self):
        day = (datetime.now() + timedelta(days=1)).date().isoformat()
        dates = scheduler.calendar(day, ['18:00', '09:00'], 5)
        self.assertEqual(len(dates), 5)
        self.assertEqual(datetime.fromisoformat(dates[0]).hour, 9)
        self.assertEqual(datetime.fromisoformat(dates[2]).date(), datetime.fromisoformat(dates[0]).date() + timedelta(days=1))

    def test_persistence_duplicate_and_due(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / 'projects' / 'Channel' / 'project'
            export = project / 'export'
            export.mkdir(parents=True)
            (export / 'short_01.mp4').write_bytes(b'test')
            with patch.object(scheduler.paths, 'PROJECTS_DIR', root / 'projects'), patch.object(scheduler, 'store', return_value=root / 'calendar'):
                day = (datetime.now() + timedelta(days=1)).date().isoformat()
                selection = [{'project': 'Channel/project', 'video': 'export/short_01.mp4'}]
                scheduler.prepare(selection, day, ['09:00'], 'unspoken', save=True)
                with self.assertRaises(ValueError):
                    scheduler.prepare(selection, day, ['09:00'], 'unspoken', save=True)
                with patch.object(scheduler, 'executer_lot_upload') as upload:
                    scheduler.tick()
                    upload.assert_not_called()
                    task = scheduler.tasks()[0]
                    self.assertEqual(task['account_id'], 'unspoken')
                    task['due_at'] = (datetime.now().astimezone() - timedelta(minutes=1)).isoformat()
                    scheduler._write_json_atomic(scheduler.store() / (task['task_id'] + '.json'), task)
                    scheduler.tick()
                    upload.assert_called_once()

    def test_escape_rejected(self):
        with self.assertRaises(ValueError):
            scheduler.prepare([{'project': '../outside', 'video': 'x.mp4'}], '2099-01-01', ['09:00'], 'unspoken')

if __name__ == '__main__':
    unittest.main()
