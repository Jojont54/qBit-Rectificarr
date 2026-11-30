"""Restore qBittorrent display names from verified Arr grab history."""
import logging
import posixpath
import re

LOG = logging.getLogger('qbit_rectificarr')


def rename_torrent(qbit, torrent_hash, target):
    response = qbit.session.post(
        f'{qbit.base_url}/api/v2/torrents/rename',
        data={'hash': torrent_hash, 'name': target}, timeout=30,
    )
    response.raise_for_status()


def verified_title(app, arr, item, download_id):
    # Use only grabbed history belonging to the exact torrent hash.
    candidates = set()
    for event in arr.history_for(item):
        if str(event.get('downloadId') or '').lower() != download_id:
            continue
        if str(event.get('eventType') or '').lower() not in ('grabbed', '1'):
            continue
        title = event.get('sourceTitle')
        if isinstance(title, str) and title.strip() and app.looks_like_release_name(title):
            target = title.strip()
            if app.is_media_path(target):
                target = posixpath.splitext(target)[0]
            if target and '/' not in target and '\\' not in target and '\x00' not in target:
                candidates.add(target)
    if len(candidates) != 1:
        LOG.warning('skipping %s: expected one verified grabbed title, got %s', download_id, len(candidates))
        return None
    return next(iter(candidates))


def media_matches_release(app, media_type, target, files, dry_run=False):
    if media_type == 'radarr':
        media = app.radarr_media_files_for_rename(files)
        if not media:
            return False
        actual = posixpath.splitext(posixpath.basename(media[0].get('name', '')))[0]
        return dry_run or actual == app.safe_filename(target)

    media = app.media_files_for_rename(files)
    if not media:
        return False
    source_episode = app.episode_token_from_text(target)
    # Never label a multi-file torrent with one episode's release title.
    if len(media) > 1 and source_episode:
        return False
    # Do not guess numbering for daily/anime releases or ambiguous season packs.
    # Require the upstream episode parser to identify every media file.
    season_match = re.search(r'(?<![A-Za-z0-9])S(\d{1,2})(?![A-Za-z0-9])', target, re.I)
    if not source_episode and not season_match:
        return False
    expected_paths = set()
    episode_tokens = set()
    for file in media:
        path = file.get('name', '')
        token = app.episode_token_from_path(path)
        if not token or (source_episode and token != source_episode):
            return False
        token_season = re.match(r'S(\d{1,2})E', token, re.I)
        if not token_season or (season_match and int(token_season.group(1)) != int(season_match.group(1))):
            return False
        if token in episode_tokens:
            return False
        episode_tokens.add(token)
        expected = app.build_sonarr_basename(target, path, force_file_episode=len(media) > 1)
        if not expected:
            return False
        expected_path = posixpath.join(posixpath.dirname(path), expected)
        if expected_path in expected_paths:
            return False
        expected_paths.add(expected_path)
        if not dry_run and posixpath.basename(path) != expected:
            return False
    return True


def correct_display_names(app, arr, qbit, dry_run=False):
    media_type = arr.config.media_type
    if media_type not in ('radarr', 'sonarr'):
        return 0
    category = (arr.config.qbittorrent_category or '').strip().lower()
    torrents = {str(t.get('hash') or '').lower(): t for t in qbit.torrents() if t.get('hash')}
    corrected = 0
    seen = set()
    for item in arr.queue():
        message = ' '.join(app.get_status_messages(item)).lower()
        if 'not a custom format upgrade' not in message:
            continue
        if "wasn't grabbed by" in message or 'was not grabbed by' in message:
            continue
        download_id = str(item.get('downloadId') or '').lower()
        if not download_id or download_id in seen:
            continue
        seen.add(download_id)
        torrent = torrents.get(download_id)
        if not torrent or (category and (torrent.get('category') or '').strip().lower() != category):
            continue
        try:
            target = verified_title(app, arr, item, download_id)
            if not target or target == torrent.get('name'):
                continue
            if not media_matches_release(app, media_type, target, qbit.files(torrent['hash']), dry_run):
                LOG.warning('skipping torrent rename: media files do not match verified release or episode numbering is ambiguous (%s)', download_id)
                continue
            LOG.info('%sRenaming torrent: %s -> %s', '[dry-run] ' if dry_run else '', torrent.get('name'), target)
            if not dry_run:
                rename_torrent(qbit, torrent['hash'], target)
            corrected += 1
        except Exception:
            LOG.exception('torrent rename failed for %s', download_id)
    LOG.info('%s torrent names corrected=%s%s', media_type.capitalize(), corrected, ' (dry-run)' if dry_run else '')
    return corrected
