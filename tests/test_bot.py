import asyncio
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import bot
from maigret.result import MaigretCheckResult, MaigretCheckStatus


def test_merge_sites_into_messages_empty():
    assert bot.merge_sites_into_messages([]) == ['No accounts found!']


def test_merge_sites_into_messages_single_message():
    links = ['[a](https://a.example)', '[b](https://b.example)']
    assert bot.merge_sites_into_messages(links) == [
        '2 accounts found:\n[a](https://a.example), [b](https://b.example)'
    ]


def test_merge_sites_into_messages_respects_telegram_limit_and_keeps_everything():
    links = [f'[site{i}](https://example.com/user/{i})' for i in range(400)]
    messages = bot.merge_sites_into_messages(links)

    assert len(messages) > 1
    assert all(len(m) <= bot.TELEGRAM_MESSAGE_LIMIT for m in messages)
    assert messages[0].startswith('400 accounts found:\n')
    # no link is lost, none is duplicated, no message starts with a comma
    joined = ', '.join(m.split('\n', 1)[1] if i == 0 else m for i, m in enumerate(messages))
    assert joined.split(', ') == links
    assert not any(m.startswith(',') or m.startswith(' ') for m in messages[1:])


@pytest.mark.parametrize('text,expected', [
    ('@someuser', 'someuser'),
    ('  some.user-name_1\n', 'some.user-name_1'),
    ('abcd', None),
    ('abcde\nfghij', None),
    ('abcde fghij', None),
    ('', None),
    (None, None),
])
def test_parse_username(text, expected):
    assert bot.parse_username(text) == expected


def _result(status, similar=False):
    return {
        'status': MaigretCheckResult('user', 'Site', 'https://s.example/user', status),
        'url_user': 'https://s.example/user',
        'is_similar': similar,
    }


def _search(monkeypatch, results, pdf_fail=False):
    async def fake_search(username):
        return results

    monkeypatch.setattr(bot, 'maigret_search', fake_search)
    monkeypatch.setattr(bot, 'generate_report_context', lambda r: {})

    def fake_pdf(path, context):
        if pdf_fail:
            raise RuntimeError('no pdf backend')
        open(path, 'wb').write(b'%PDF')

    monkeypatch.setattr(bot, 'save_pdf_report', fake_pdf)
    return asyncio.run(bot.search('someuser'))


def test_search_returns_links_and_pdf_for_claimed_accounts(monkeypatch):
    results = {
        'A': _result(MaigretCheckStatus.CLAIMED),
        'B': _result(MaigretCheckStatus.AVAILABLE),
        'C': _result(MaigretCheckStatus.CLAIMED, similar=True),
    }
    messages, claimed, report = _search(monkeypatch, results)

    assert messages == ['1 accounts found:\n[A](https://s.example/user)']
    assert len(claimed) == 2
    assert os.path.isfile(report)
    bot.remove_report(report)
    assert not os.path.exists(os.path.dirname(report))


def test_search_without_accounts_leaves_no_report(monkeypatch):
    messages, claimed, report = _search(monkeypatch, {'B': _result(MaigretCheckStatus.AVAILABLE)})
    assert (messages, claimed, report) == ([], [], None)


def test_search_still_answers_when_pdf_cannot_be_built(monkeypatch):
    messages, claimed, report = _search(
        monkeypatch, {'A': _result(MaigretCheckStatus.CLAIMED)}, pdf_fail=True
    )
    assert messages and report is None


def test_search_reports_maigret_errors(monkeypatch):
    async def boom(username):
        raise RuntimeError('boom')

    monkeypatch.setattr(bot, 'maigret_search', boom)
    messages, claimed, report = asyncio.run(bot.search('someuser'))
    assert messages == ['An error occurred, send username once again.']
    assert (claimed, report) == ([], None)


def test_bundled_database_loads_and_has_sites():
    db = bot.MaigretDatabase().load_from_path(bot.MAIGRET_DB_FILE)
    sites = db.ranked_sites_dict(top=bot.TOP_SITES_COUNT, disabled=False)
    assert len(sites) >= 1000
    assert not any(s.disabled for s in sites.values())
