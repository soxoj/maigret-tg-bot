import logging
import os
import re
import tempfile

import maigret
from maigret.result import MaigretCheckStatus
from maigret.sites import MaigretDatabase
from maigret.report import save_pdf_report, generate_report_context
from telethon.sync import TelegramClient, events

API_ID = os.getenv('API_ID')
API_HASH = os.getenv('API_HASH')

# The site database that ships with the installed Maigret, so the bot always
# matches the Maigret version it runs (upgrade Maigret to get new sites).
MAIGRET_DB_FILE = os.path.join(os.path.dirname(maigret.__file__), 'resources', 'data.json')
id_type = "username"
USERNAME_REGEXP = r'^[a-zA-Z0-9-_\.]{5,}$'
ADMIN_USERNAME = '@soxoj'

# top popular sites from the Maigret database
TOP_SITES_COUNT = 1500
# Maigret HTTP requests timeout
TIMEOUT = 30
# Telegram text message size limit
TELEGRAM_MESSAGE_LIMIT = 4096


def setup_logger(log_level, name):
    logger = logging.getLogger(name)
    logger.setLevel(log_level)
    return logger


async def maigret_search(username):
    """
        Main Maigret search function
    """
    logger = setup_logger(logging.WARNING, 'maigret')

    db = MaigretDatabase().load_from_path(MAIGRET_DB_FILE)

    sites = db.ranked_sites_dict(top=TOP_SITES_COUNT, disabled=False)

    results = await maigret.search(username=username,
                                   site_dict=sites,
                                   timeout=TIMEOUT,
                                   logger=logger,
                                   id_type=id_type,
                                   )
    return results


def merge_sites_into_messages(found_sites, limit=TELEGRAM_MESSAGE_LIMIT):
    """
        Join links to found accounts and make telegram messages list,
        each one not longer than the Telegram message size limit
    """
    if not found_sites:
        return ['No accounts found!']

    prefix = f'{len(found_sites)} accounts found:\n'
    messages = []
    current = ''

    for link in found_sites:
        candidate = f'{current}, {link}' if current else link
        if current and len(prefix) + len(candidate) > limit:
            messages.append(prefix + current)
            prefix = ''
            current = link
        else:
            current = candidate

    messages.append(prefix + current)
    return messages


def parse_username(text):
    """
        Return a valid username from a user message, or None
    """
    text = (text or '').strip().lstrip('@')
    return text if re.fullmatch(USERNAME_REGEXP, text) else None


async def search(username):
    """
        Do Maigret search on a chosen username
        :return:
            - list of telegram messages
            - list of dicts with found results data
            - path to a PDF report, or None if it could not be made
    """
    try:
        results = await maigret_search(username)
    except Exception as e:
        logging.error(e)
        return ['An error occurred, send username once again.'], [], None

    found_exact_accounts = []

    for site, data in results.items():
        if data['status'].status != MaigretCheckStatus.CLAIMED:
            continue
        url = data['url_user']
        account_link = f'[{site}]({url})'

        # filter inaccurate results
        if not data.get('is_similar'):
            found_exact_accounts.append(account_link)

    if not found_exact_accounts:
        return [], [], None

    messages = merge_sites_into_messages(found_exact_accounts)

    # full found results data
    claimed = [x for x in results.values() if x['status'].status == MaigretCheckStatus.CLAIMED]

    # the PDF is a bonus: the text answer is sent even if it cannot be built
    report_path = None
    try:
        report_context = generate_report_context([(username, id_type, results)])
        report_dir = tempfile.mkdtemp(prefix='maigret-bot-')
        report_path = os.path.join(report_dir, f'{username}_report.pdf')
        save_pdf_report(report_path, report_context)
    except Exception as e:
        logging.error(e)
        remove_report(report_path)
        report_path = None

    return messages, claimed, report_path


def remove_report(report_path):
    """
        Delete a temporary report file and its folder
    """
    if not report_path:
        return
    try:
        if os.path.isfile(report_path):
            os.remove(report_path)
        os.rmdir(os.path.dirname(report_path))
    except OSError as e:
        logging.warning(e)


if __name__ == '__main__':
    logging.basicConfig(
        format='[%(filename)s:%(lineno)d] %(levelname)-3s  %(asctime)s      %(message)s',
        datefmt='%H:%M:%S',
        level=logging.WARNING,
    )

    bot_logger = setup_logger(logging.INFO, 'maigret-bot')
    bot_logger.info('I am started.')

    with TelegramClient('name', API_ID, API_HASH) as client:
        #or if you want to use it in specified chat: @client.on(events.NewMessage(chats=(['chat_username'])))
        @client.on(events.NewMessage())
        async def handler(event):
            text = event.message.message

            bot_logger.info(f'Got a message: {text}')

            # checking for username format
            msg = parse_username(text)

            if not msg:
                bot_logger.warning('Wrong username format!')
                await event.reply('Username must be more than 4 characters '
                                  'and can only consist of Latin letters, '
                                  'numbers, dots, minus and underscore.')
                return

            async with client.action(event.chat_id, 'typing'):
                bot_logger.info(f'Started a search by username {msg}.')
                await event.reply(f'Searching by username `{msg}`...')

            # call Maigret
            output_messages, sites, report_path = await search(msg)
            bot_logger.info(f'Completed: {len(sites)} sites/results and {len(output_messages)} text messages.')

            try:
                if not output_messages:
                    await event.reply('No accounts found!')
                else:
                    for output_message in output_messages:
                        await event.reply(output_message)
                    if report_path:
                        async with client.action(event.chat_id, 'document') as action:
                            await client.send_file(event.chat_id, report_path,
                                                   reply_to=event.message,
                                                   progress_callback=action.progress)
            except Exception as e:
                bot_logger.error(e, exc_info=True)
                await event.reply('Unexpected error has been occurred. '
                                  f'Write a message {ADMIN_USERNAME}, he will fix it.')
            finally:
                remove_report(report_path)


        # uncomment to send you message on each script launch
        # client.send_message(ADMIN_USERNAME, 'Go!')
        client.run_until_disconnected()
