import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import main as upstream
from torrent_display_name import correct_display_names, media_matches_release

HASH = 'a' * 40
TITLE = 'Example.Movie.2014.MULTI.VFF.1080p.BLURAY.AAC.5.1.x265-GROUP'
OLD = 'Example.Movie.2014.VFF.1080p.BluRay.AC3.5.1.x265-GROUP'


class DisplayNameTests(unittest.TestCase):
    def setUp(self):
        self.arr = Mock()
        self.arr.config = SimpleNamespace(media_type='radarr', qbittorrent_category='movies')
        self.item = {'downloadId': HASH.upper(), 'statusMessages': [
            {'title': 'Import pending', 'messages': ['Not a Custom Format upgrade']}]}
        self.arr.queue.return_value = [self.item]
        self.event = {'downloadId': HASH, 'eventType': 'grabbed', 'sourceTitle': TITLE}
        self.arr.history_for.return_value = [self.event]
        self.qbit = Mock()
        self.qbit.base_url = 'http://example.invalid:8080'
        self.torrent = {'hash': HASH, 'name': OLD, 'category': 'movies'}
        self.qbit.torrents.return_value = [self.torrent]
        self.qbit.files.return_value = [{'name': OLD + '/' + TITLE + '.mkv', 'size': 1000}]

    def run_fix(self, dry_run=False):
        return correct_display_names(upstream, self.arr, self.qbit, dry_run)

    def test_torrent_only(self):
        self.assertEqual(self.run_fix(), 1)
        self.qbit.session.post.assert_called_once_with(
            'http://example.invalid:8080/api/v2/torrents/rename',
            data={'hash': HASH, 'name': TITLE}, timeout=30)
        self.qbit.session.post.return_value.raise_for_status.assert_called_once()
        self.qbit.rename_file.assert_not_called()

    def test_dry_run(self):
        self.qbit.files.return_value = [{'name': OLD + '.mkv'}]
        self.assertEqual(self.run_fix(True), 1)
        self.qbit.session.post.assert_not_called()

    def test_wrong_hash(self):
        self.item['downloadId'] = 'b' * 40
        self.assertEqual(self.run_fix(), 0)
        self.qbit.session.post.assert_not_called()

    def test_wrong_history(self):
        self.event['downloadId'] = 'b' * 40
        self.assertEqual(self.run_fix(), 0)
        self.qbit.session.post.assert_not_called()

    def test_ambiguous_history(self):
        self.arr.history_for.return_value.append(dict(self.event, sourceTitle=OLD))
        self.assertEqual(self.run_fix(), 0)
        self.qbit.session.post.assert_not_called()

    def test_already_correct(self):
        self.torrent['name'] = TITLE
        self.assertEqual(self.run_fix(), 0)
        self.qbit.session.post.assert_not_called()

    def test_category(self):
        self.torrent['category'] = 'other'
        self.assertEqual(self.run_fix(), 0)
        self.qbit.session.post.assert_not_called()

    def setup_sonarr(self, title, files):
        self.arr.config.media_type = 'sonarr'
        self.arr.config.qbittorrent_category = 'tv'
        self.torrent['category'] = 'tv'
        self.torrent['name'] = 'Series.Old.1080p'
        self.event['sourceTitle'] = title
        self.qbit.files.return_value = [
            {'name': name, 'size': 10 if 'sample' in name else 1000} for name in files]

    def test_sonarr_episode(self):
        title = 'Series.S01E02.MULTI.VFF.1080p'
        self.setup_sonarr(title, [title + '.mkv'])
        self.assertEqual(self.run_fix(), 1)
        self.assertEqual(self.qbit.session.post.call_args.kwargs['data']['name'], title)

    def test_sonarr_pack(self):
        title = 'Series.S01.MULTI.VFF.1080p'
        self.setup_sonarr(title, [
            'old/Series.S01E01.MULTI.VFF.1080p.mkv',
            'old/Series.S01E02.MULTI.VFF.1080p.mkv',
            'old/sample.mkv', 'old/notes.nfo'])
        self.arr.queue.return_value = [self.item, dict(self.item, id=2)]
        self.assertEqual(self.run_fix(), 1)
        self.qbit.session.post.assert_called_once()
        self.assertEqual(self.qbit.session.post.call_args.kwargs['data']['name'], title)
        self.qbit.rename_file.assert_not_called()

    def test_sonarr_pack_dry_run(self):
        self.setup_sonarr('Series.S01.MULTI.VFF.1080p', [
            'old/Series.S01E01.mkv', 'old/Series.S01E02.mkv'])
        self.assertEqual(self.run_fix(True), 1)
        self.qbit.session.post.assert_not_called()

    def test_sonarr_pack_incomplete_file_rename(self):
        self.setup_sonarr('Series.S01.MULTI.VFF.1080p', [
            'Series.S01E01.MULTI.VFF.1080p.mkv', 'Series.S01E02.mkv'])
        self.assertEqual(self.run_fix(), 0)
        self.qbit.session.post.assert_not_called()

    def test_sonarr_pack_episode_title(self):
        self.setup_sonarr('Series.S01E01.MULTI.VFF.1080p', [
            'Series.S01E01.mkv', 'Series.S01E02.mkv'])
        self.assertEqual(self.run_fix(True), 0)
        self.qbit.session.post.assert_not_called()

    def test_sonarr_unknown_episode(self):
        self.setup_sonarr('Series.S01.MULTI.VFF.1080p', ['unknown.mkv'])
        self.assertEqual(self.run_fix(True), 0)
        self.qbit.session.post.assert_not_called()

    def test_sonarr_wrong_season(self):
        self.setup_sonarr('Series.S01.MULTI.VFF.1080p', ['Series.S02E01.mkv'])
        self.assertEqual(self.run_fix(True), 0)
        self.qbit.session.post.assert_not_called()

    def test_sonarr_wrong_episode(self):
        self.setup_sonarr('Series.S01E01.MULTI.VFF.1080p', ['Series.S01E02.mkv'])
        self.assertEqual(self.run_fix(True), 0)
        self.qbit.session.post.assert_not_called()

    def test_sonarr_conflicting_history(self):
        self.setup_sonarr('Series.S01.MULTI.VFF.1080p', ['Series.S01E01.MULTI.VFF.1080p.mkv'])
        self.arr.history_for.return_value.append(dict(self.event, sourceTitle='Other.S01.1080p'))
        self.assertEqual(self.run_fix(), 0)
        self.qbit.session.post.assert_not_called()

    def test_sonarr_duplicate_episode(self):
        self.setup_sonarr('Series.S01.MULTI.VFF.1080p', [
            'a/Series.S01E01.mkv', 'b/Series.S01E01.mkv'])
        self.assertEqual(self.run_fix(True), 0)
        self.qbit.session.post.assert_not_called()

    def test_other_app_unchanged(self):
        self.arr.config.media_type = 'other'
        self.assertEqual(self.run_fix(), 0)
        self.qbit.torrents.assert_not_called()

    def test_mkv_not_corrected(self):
        self.qbit.files.return_value = [{'name': OLD + '.mkv'}]
        self.assertEqual(self.run_fix(), 0)
        self.qbit.session.post.assert_not_called()

    def test_no_media(self):
        self.qbit.files.return_value = []
        self.assertEqual(self.run_fix(), 0)
        self.qbit.session.post.assert_not_called()

    def test_unrelated_error(self):
        self.item['statusMessages'][0]['messages'] = ['Unknown movie']
        self.assertEqual(self.run_fix(), 0)
        self.qbit.session.post.assert_not_called()


if __name__ == '__main__':
    unittest.main()
