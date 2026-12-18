"""Additional Astrobotany features for the NomadNet port.

Version: 1.4
Author: Brad Brown Jr (KC1JMH)

Adapted from Astrobotany by Michael Lazar and Botany by Jacob Funke.
See data/astrobotany/LICENSE.
"""
import hashlib
import os
import struct
import tempfile
import random
import re
import time
import uuid
from datetime import datetime, timezone

import bbs
import astro_art
import rnsapps as ra

VERSION = "1.4"
DAY = 86400
FILE = "astrobotany.json"
COLORS = ("red", "orange", "yellow", "green", "blue", "indigo", "violet", "white", "black", "gold")
PRICES = {"fertilizer": 75, "postcard": 50, "fancy postcard": 125,
          "cool postcard": 125, "romantic postcard": 125, "fence": 300, "synthesizer": 300}


def catalog():
    return ra.load_json(os.path.join(ra.APP_ROOT, 'data', 'astrobotany', 'catalog.json'), {'badges': [], 'mutations': []})


def daily_badge(now):
    day = int(now // DAY)
    badge = catalog()['badges'][200 + (day + 50) % 100]
    return '{}-{}'.format(badge['series'], badge['number']), badge['name'], random.Random(day).randint(300, 800)


def badge_name(badge_id):
    for b in catalog()['badges']:
        if badge_id == '{}-{}'.format(b['series'], b['number']):
            return b['name']
    return ''


def inventory(player):
    return player.setdefault('items', {})


def count(player, item):
    if item == 'fertilizer':
        return player.get('fertilizer', 0)
    return player.get('items', {}).get(item, 0)


def change(player, item, amount):
    if item == 'fertilizer':
        player['fertilizer'] = count(player, item) + amount
    else:
        items = inventory(player)
        items[item] = items.get(item, 0) + amount
        if not items[item]:
            del items[item]


def art_mode(ident, data):
    """Use a saved preference for registered visitors, or a page-local choice."""
    if ident and ra.handle_for(ident):
        return data.get('players', {}).get(ident, {}).get('art_mode', 'color')
    return 'mono' if ra.arg('ink') == 'mono' else 'color'


def art_option(ident, data, target=''):
    mode = art_mode(ident, data)
    new_mode = 'mono' if mode == 'color' else 'color'
    label = 'B&W (less data)' if mode == 'color' else 'Use color'
    args = {'plant': target} if target else {}
    if ident and ra.handle_for(ident):
        args.update(ra.token_vars('astro-display'), action='display', mode=new_mode)
    else:
        args['ink'] = new_mode
    return ra.dim('Art: {}  '.format('color' if mode == 'color' else 'B&W')) + ra.link(label, 'astro', **args)


def name(owner, players):
    badge = players.get(owner, {}).get('badge', '')
    label = ra.esc(ra.display_name(owner))
    if badge and badge_name(badge):
        label += ra.dim(' [' + badge_name(badge) + ']')
    return label + ra.sysop_badge(owner)


NOTES = {'G3': 55, 'A3': 57, 'B3': 59, 'C4': 60, 'D4': 62, 'E4': 64,
         'F4': 65, 'G4': 67, 'A4': 69, 'B4': 71, 'C5': 72, 'D5': 74, 'E5': 76}
DEFAULT_SONG = ['A3', 'C4', 'A4', '-', 'A3', 'C4', 'A4', '-',
                'B4', '-', 'C5', 'B4', 'C5', 'B4', 'G4', 'E4']


def song_file(ident):
    return hashlib.sha256(ident.encode('ascii')).hexdigest()[:32] + '.mid'


def variable_length(number):
    values = [number & 127]
    number >>= 7
    while number:
        values.insert(0, (number & 127) | 128)
        number >>= 7
    return bytes(values)


def midi(notes, tempo):
    """Build a small, single-track MIDI file without external packages."""
    events = [(0, b'\xff\x51\x03' + (60000000 // tempo).to_bytes(3, 'big'))]
    i = 0
    while i < len(notes):
        note = notes[i]
        j = i + 1
        while j < len(notes) and notes[j] == '-':
            j += 1
        if note in NOTES:
            events.append((i * 480, bytes((0x90, NOTES[note], 100))))
            events.append((j * 480 - 1, bytes((0x80, NOTES[note], 0))))
        i = j
    events.sort(key=lambda event: event[0])
    track, last = bytearray(), 0
    for when, event in events:
        track.extend(variable_length(when - last))
        track.extend(event)
        last = when
    track.extend(b'\x00\xff\x2f\x00')
    return b'MThd' + struct.pack('>IHHH', 6, 0, 1, 480) + b'MTrk' + struct.pack('>I', len(track)) + track


def publish_song(ident, notes, tempo):
    folder = os.path.join(bbs.files_dir('public'), 'botany')
    os.makedirs(folder, exist_ok=True)
    target = os.path.join(folder, song_file(ident))
    fd, tmp = tempfile.mkstemp(prefix='.song-', dir=folder)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(midi(notes, tempo))
        os.chmod(tmp, 0o644)
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def perform(ident, action, now, current, stage):
    """Apply one action in the same lock as plant care."""
    if not ident or not ra.handle_for(ident):
        return False, 'Identify and register a handle to play.'
    with ra.locked('astrobotany'):
        data = ra.load_json(ra.data_path(FILE), {'plants': {}, 'players': {}})
        plants, players = data.setdefault('plants', {}), data.setdefault('players', {})
        if ident not in plants and action != 'display':
            return False, 'Start a plant first.'
        player = players.setdefault(ident, {})
        if now - player.get('last_action', 0) < 2:
            return False, 'Wait a moment before the next action.'
        target = ra.arg('plant')
        if action == 'display':
            mode = ra.arg('mode')
            if mode not in ('color', 'mono'):
                return False, 'Unknown artwork setting.'
            player['art_mode'] = mode
            note = 'Artwork setting saved.'
        elif action == 'holiday_gift':
            date = datetime.fromtimestamp(now, timezone.utc)
            if date.month != 12 or date.day < 20:
                return False, 'The holiday gift is available December 20 through 31 UTC.'
            if player.get('holiday_gift_year') == date.year:
                return False, 'You already claimed this year\'s gift.'
            change(player, 'christmas cheer', 1)
            player['holiday_gift_year'] = date.year
            note = 'You received a bottle of Christmas cheer.'
        elif action == 'cheer':
            if current(plants[ident], now).get('dead'):
                return False, 'You can apply Christmas cheer to a living plant.'
            if player.get('christmas_until', 0) > now:
                return False, 'Your plant is already decorated.'
            if count(player, 'christmas cheer') < 1:
                return False, 'You have no Christmas cheer.'
            change(player, 'christmas cheer', -1)
            player['christmas_until'] = now + 2 * DAY
            note = 'Your plant is decorated for two days.'
        elif action == 'rename':
            value = ' '.join(ra.field('name').split())
            if not value or len(value) > 30:
                return False, 'Enter a plant name of 1 to 30 characters.'
            plants[ident]['name'] = value
            note = 'Plant renamed.'
        elif action == 'purchase':
            item = ra.unquote(ra.arg('item'))
            badge_id, _, badge_price = daily_badge(now)
            if item == 'badge:' + badge_id:
                price = badge_price
            else:
                price = PRICES.get(item)
            if price is None:
                return False, 'That item is not for sale.'
            if player.get('coins', 0) < price:
                return False, 'You do not have enough coins.'
            player['coins'] -= price
            change(player, item, 1)
            note = 'Purchase complete.'
        elif action == 'equip':
            badge = ra.unquote(ra.arg('item'))
            if badge and (not badge.startswith('badge:') or not badge_name(badge[6:]) or not count(player, badge)):
                return False, 'You do not own that badge.'
            player['badge'] = badge[6:] if badge else ''
            note = 'Badge updated.'
        elif action in ('fence_on', 'fence_off'):
            if action == 'fence_on':
                if player.get('fence') or count(player, 'fence') < 1:
                    return False, 'You need an unused garden fence.'
                change(player, 'fence', -1)
                player['fence'] = True
                note = 'Your fence is up.'
            else:
                if not player.get('fence'):
                    return False, 'You have no fence up.'
                if ra.arg('ok') != '1':
                    return False, 'Confirm before removing your fence.'
                player['fence'] = False
                note = 'Fence removed.'
        elif action == 'petal':
            if not re.fullmatch(r'[0-9a-f]{32}', target or '') or target not in plants:
                return False, 'That plant is not in the garden.'
            p = current(plants[target], now)
            if p.get('dead') or stage(p) != 4:
                return False, 'Petals can be picked from flowering plants.'
            picks = player.setdefault('petal_picks', {})
            day = int(now // DAY)
            if picks.get(target) == day:
                return False, 'You already picked a petal here today.'
            color = p['color'] if p['color'] != 'rainbow' else random.choice(COLORS)
            change(player, color + ' petal', 1)
            player['petal_picks'] = {k: v for k, v in picks.items() if v == day}
            player['petal_picks'][target] = day
            note = 'You picked a {} petal.'.format(color)
        elif action == 'tribute':
            color = ra.arg('color')
            if color not in COLORS:
                return False, 'Unknown petal color.'
            amount = count(player, color + ' petal')
            if not amount:
                return False, 'You have no {} petals.'.format(color)
            change(player, color + ' petal', -amount)
            bonus = 3 if color == COLORS[int(now // DAY) % len(COLORS)] else 1
            player['karma'] = player.get('karma', 0) + amount * bonus
            data['petals_offered'] = data.get('petals_offered', 0) + amount
            note = 'You offer {} petals and receive {} karma.'.format(amount, amount * bonus)
        elif action == 'set_song':
            if not count(player, 'synthesizer'):
                return False, 'Buy a synthesizer first.'
            notes = ra.field('notes').upper().split()
            try:
                tempo = int(ra.field('tempo'))
            except ValueError:
                return False, 'Tempo must be between 60 and 240.'
            if not 60 <= tempo <= 240 or len(notes) != 16 or any(n not in NOTES and n not in ('.', '-') for n in notes) or notes[0] == '-':
                return False, 'Enter 16 valid notes and a tempo from 60 to 240.'
            publish_song(ident, notes, tempo)
            player['song'] = {'notes': notes, 'tempo': tempo}
            note = 'Song saved. The download may take a few minutes to appear.'
        elif action == 'post':
            body = ' '.join(ra.field('message').split())
            if not body or len(body) > 200:
                return False, 'Enter a message of up to 200 characters.'
            board = data.setdefault('board', [])
            board.append({'id': uuid.uuid4().hex[:12], 'author': ident, 'text': body, 'time': now})
            data['board'] = board[-500:]
            note = 'Message posted.'
        elif action == 'delete_post':
            msg = next((m for m in data.get('board', []) if m.get('id') == ra.arg('id')), None)
            if not msg or (msg['author'] != ident and not ra.is_sysop(ident)):
                return False, 'You cannot delete that message.'
            if ra.arg('ok') != '1':
                return False, 'Confirm before deleting the message.'
            data['board'].remove(msg)
            note = 'Message deleted.'
        elif action == 'send_card':
            recipient = ra.arg('to')
            subject = ' '.join(ra.field('subject').split())
            body = ' '.join(ra.field('message').split())
            postcard = ra.unquote(ra.arg('card'))
            gift = ra.field('gift').strip().lower()
            if not re.fullmatch(r'[0-9a-f]{32}', recipient or '') or recipient not in plants:
                return False, 'That gardener is not in the garden.'
            if postcard not in ('postcard', 'fancy postcard', 'cool postcard', 'romantic postcard') or not count(player, postcard):
                return False, 'You do not have that postcard.'
            if not subject or len(subject) > 50 or not body or len(body) > 200:
                return False, 'Enter a subject (50 characters) and message (200 characters).'
            valid_gift = gift in PRICES or gift in (c + ' petal' for c in COLORS) or (gift.startswith('badge:') and bool(badge_name(gift[6:])))
            if gift and (not valid_gift or count(player, gift) < (2 if gift == postcard else 1)):
                return False, 'You do not have that gift.'
            cards = data.setdefault('postcards', [])
            if sum(1 for m in cards if m['to'] == recipient) >= 100:
                return False, "That gardener's mailbox is full."
            change(player, postcard, -1)
            if gift:
                change(player, gift, -1)
            cards.append({'id': uuid.uuid4().hex[:12], 'from': ident, 'to': recipient, 'subject': subject,
                          'text': body, 'style': postcard, 'gift': gift, 'time': now, 'claimed': not bool(gift)})
            note = 'Postcard sent.'
        elif action == 'claim':
            card = next((m for m in data.get('postcards', []) if m['id'] == ra.arg('id') and m['to'] == ident), None)
            if not card or not card.get('gift') or card.get('claimed'):
                return False, 'There is no gift to claim.'
            change(player, card['gift'], 1)
            card['claimed'] = True
            note = 'Gift added to your inventory.'
        elif action == 'delete_card':
            card = next((m for m in data.get('postcards', []) if m['id'] == ra.arg('id') and m['to'] == ident), None)
            if not card:
                return False, 'Postcard not found.'
            if not card.get('claimed', True):
                return False, 'Claim the gift before deleting this postcard.'
            if ra.arg('ok') != '1':
                return False, 'Confirm before deleting this postcard.'
            data['postcards'].remove(card)
            note = 'Postcard deleted.'
        else:
            return False, 'Unknown action.'
        player['last_action'] = now
        ra.save_json(ra.data_path(FILE), data)
        return True, note


def view(which, ident, data, now, current, stage):
    """Render the garden's extra screens. Returns None for the main screen."""
    if which not in ('store', 'inventory', 'pond', 'board', 'scores', 'mailbox', 'compose', 'rename', 'synth', 'map'):
        return None
    plants, players = data.get('plants', {}), data.get('players', {})
    player = players.get(ident, {})
    playing = bool(ident and ident in plants and ra.handle_for(ident))
    out = [ra.heading('Botany')]
    if not playing and which in ('store', 'inventory', 'compose', 'mailbox', 'rename', 'synth'):
        return out + ['Identify, register, and start a plant first.', ra.nav(('Garden', 'astro'))]
    if which == 'store':
        out += [ra.heading('Store', 2), ra.dim('Your coins: {}'.format(player.get('coins', 0))), '']
        for item, price in PRICES.items():
            out.append(ra.link('Buy ' + item, 'astro', view='store', action='purchase', **ra.token_vars('astro-purchase'), item=ra.quote(item)) + ra.dim('  {} coins'.format(price)))
        bid, bname, price = daily_badge(now)
        out += ['', ra.dim("Today's badge: {} ({} coins)".format(bname, price)),
                ra.link('Buy badge', 'astro', view='store', action='purchase', **ra.token_vars('astro-purchase'), item=ra.quote('badge:' + bid))]
    elif which == 'inventory':
        out += [ra.heading('Inventory', 2), ra.dim('Coins: {}  Karma: {}'.format(player.get('coins', 0), player.get('karma', 0))),
                'Fertilizer: {}'.format(player.get('fertilizer', 0))]
        for item, quantity in sorted(player.get('items', {}).items()):
            label = badge_name(item[6:]) if item.startswith('badge:') else item
            out.append(ra.esc(label) + ': ' + str(quantity))
            if item.startswith('badge:') and badge_name(item[6:]):
                out.append(ra.link('Wear ' + label, 'astro', view='inventory', action='equip', **ra.token_vars('astro-equip'), item=ra.quote(item)))
        if player.get('badge'):
            out.append(ra.link('Remove badge', 'astro', view='inventory', action='equip', **ra.token_vars('astro-equip')))
        out += ['', 'Fence: {}'.format('up' if player.get('fence') else 'down')]
        if player.get('fence'):
            out += ['Removing the fence destroys it.', ra.link('Remove fence', 'astro', view='inventory', action='fence_off', **ra.token_vars('astro-fence_off'), ok=1)]
        elif count(player, 'fence'):
            out.append(ra.link('Put up fence', 'astro', view='inventory', action='fence_on', **ra.token_vars('astro-fence_on')))
    elif which == 'pond':
        color = COLORS[int(now // DAY) % len(COLORS)]
        pond = '   ~~~~~~~~~~\n  ~~~ >< > ~~~\n   ~~~~~~~~~~'
        picture = ra.literal(pond) if art_mode(ident, data) == 'mono' else astro_art.tint(pond, '7af')
        out += [ra.heading('Pond', 2), picture,
                'Today the pond favors {} petals. They earn three times the karma.'.format(color),
                ra.dim('{} petals offered by the garden.'.format(data.get('petals_offered', 0))), '']
        if playing:
            for c in COLORS:
                n = count(player, c + ' petal')
                if n:
                    out.append(ra.link('Offer {} {} petals'.format(n, c), 'astro', view='pond', action='tribute', **ra.token_vars('astro-tribute'), color=c))
        else:
            out.append(ra.dim('Start a plant to offer petals.'))
    elif which == 'board':
        out += [ra.heading('Garden board', 2)]
        if playing:
            out += [ra.input_field('message', 40), ra.submit('Post', 'astro', 'message', view='board', action='post', **ra.token_vars('astro-post')), '']
        msgs = list(reversed(data.get('board', [])))
        pages = max(1, (len(msgs) + 7) // 8)
        page = min(max(ra.int_var('p', 1), 1), pages)
        if not msgs:
            out.append('No messages yet.')
        for msg in msgs[(page - 1) * 8:page * 8]:
            out += [name(msg['author'], players) + ': ' + ra.esc(msg['text'])]
            if ident and (ident == msg['author'] or ra.is_sysop(ident)):
                if ra.arg('delete') == msg['id']:
                    out.append(ra.link('Confirm delete', 'astro', view='board', action='delete_post', **ra.token_vars('astro-delete_post'), id=msg['id'], ok=1))
                else:
                    out.append(ra.link('Delete', 'astro', view='board', delete=msg['id']))
            out.append('')
        if page > 1:
            out.append(ra.link('< Back', 'astro', view='board', p=page - 1))
        if page < pages:
            out.append(ra.link('Next >', 'astro', view='board', p=page + 1))
    elif which == 'scores':
        out += [ra.heading('Garden rankings', 2)]
        kind = ra.var('sort', 'score')
        keys = {'score': 'Score', 'age': 'Oldest', 'generation': 'Generation', 'karma': 'Karma', 'flowers': 'Flowers'}
        if kind not in keys:
            kind = 'score'
        out += ['  '.join(ra.link(label, 'astro', view='scores', sort=k, ink=art_mode(ident, data)) for k, label in keys.items()), '', ra.bold(keys[kind])]
        entries = []
        for owner, raw in plants.items():
            p = current(raw, now)
            if p.get('dead'):
                continue
            if kind == 'flowers' and stage(p) != 4:
                continue
            value = {'score': p['score'], 'age': max(0, int((now - p['created']) // DAY)),
                     'generation': p['generation'], 'karma': players.get(owner, {}).get('karma', 0),
                     'flowers': p['score']}[kind]
            entries.append((value, owner, p))
        for value, owner, plant in sorted(entries, key=lambda x: (-x[0], x[1]))[:10]:
            text = '{} {}'.format(plant['color'], plant['species']) if kind == 'flowers' else str(value)
            out.append(ra.link(ra.display_name(owner), 'astro', plant=owner, ink=art_mode(ident, data)) + ra.sysop_badge(owner) + '  ' + ra.esc(text))
        if not entries:
            out.append('No entries yet.')
    elif which == 'map':
        out += [ra.heading('Garden map', 2)]
        owners = sorted(plants, key=lambda owner: (ra.display_name(owner).lower(), owner))
        pages = max(1, (len(owners) + 23) // 24)
        page = min(max(ra.int_var('p', 1), 1), pages)
        symbols = []
        for owner in owners[(page - 1) * 24:page * 24]:
            plant = current(plants[owner], now)
            symbols.append('x' if plant.get('dead') else '.,oO@&'[stage(plant)])
        rows = ['   ' + ' '.join(symbols[i:i + 10]) for i in range(0, len(symbols), 10)] or ['   .']
        picture = '   ~~~~~~~\n  ~ >< > ~~\n   ~~~~~~~\n\n' + '\n'.join(rows)
        out.append(ra.literal(picture) if art_mode(ident, data) == 'mono' else astro_art.tint(picture, '7c9'))
        out += [ra.dim('. seed, , seedling, o young, O mature, @ flowering, & seed-bearing, x dead'),
                ra.dim('Page {} of {}'.format(page, pages))]
        if page > 1:
            out.append(ra.link('< Back', 'astro', view='map', p=page - 1, ink=art_mode(ident, data)))
        if page < pages:
            out.append(ra.link('Next >', 'astro', view='map', p=page + 1, ink=art_mode(ident, data)))
    elif which == 'synth':
        out += [ra.heading('Plant song', 2)]
        if not count(player, 'synthesizer'):
            out += ['Buy a synthesizer in the store to make a song.', ra.link('Store', 'astro', view='store')]
        else:
            song = player.get('song', {'notes': DEFAULT_SONG, 'tempo': 200})
            out += ['Your song can be downloaded by visitors. Enter 16 notes separated by spaces. Use . for a rest and - to hold the previous note.',
                    ra.dim('Notes: G3 A3 B3 C4 D4 E4 F4 G4 A4 B4 C5 D5 E5'),
                    ra.input_field('notes', 60, ' '.join(song['notes'])),
                    ra.dim('Tempo (60 to 240)'), ra.input_field('tempo', 3, str(song['tempo'])),
                    ra.submit('Save song', 'astro', 'notes|tempo', view='synth', action='set_song', **ra.token_vars('astro-set_song'))]
            if player.get('song'):
                out += ['', ra.link('Download MIDI', '/file/botany/' + song_file(ident)),
                        ra.dim('New downloads can take a few minutes to appear.')]
    elif which == 'rename':
        out += [ra.heading('Name your plant', 2), ra.input_field('name', 30, plants[ident].get('name', '')),
                ra.submit('Save', 'astro', 'name', action='rename', **ra.token_vars('astro-rename'), plant=ident)]
    elif which == 'mailbox':
        out += [ra.heading('Postcards', 2)]
        cards = [m for m in reversed(data.get('postcards', [])) if m['to'] == ident]
        pages = max(1, (len(cards) + 7) // 8)
        page = min(max(ra.int_var('p', 1), 1), pages)
        if not cards:
            out.append('No postcards yet.')
        for card in cards[(page - 1) * 8:page * 8]:
            out += ['', ra.bold(card['subject']), 'From ' + name(card['from'], players), ra.dim(card.get('style', 'postcard')), ra.esc(card['text'])]
            if card.get('gift') and not card.get('claimed'):
                gift = card['gift']
                label = badge_name(gift[6:]) if gift.startswith('badge:') else gift
                out += ['Gift: ' + ra.esc(label), ra.link('Claim gift', 'astro', view='mailbox', action='claim', **ra.token_vars('astro-claim'), id=card['id'])]
            else:
                if ra.arg('delete') == card['id']:
                    out.append(ra.link('Confirm delete', 'astro', view='mailbox', action='delete_card', **ra.token_vars('astro-delete_card'), id=card['id'], ok=1))
                else:
                    out.append(ra.link('Delete', 'astro', view='mailbox', delete=card['id']))
        if page > 1:
            out.append(ra.link('< Back', 'astro', view='mailbox', p=page - 1))
        if page < pages:
            out.append(ra.link('Next >', 'astro', view='mailbox', p=page + 1))
    elif which == 'compose':
        target = ra.var('to')
        if not re.fullmatch(r'[0-9a-f]{32}', target or '') or target not in plants:
            out.append('That gardener is not in the garden.')
        else:
            out += [ra.heading('Send a postcard', 2), 'To ' + name(target, players),
                    ra.dim('Subject (50 characters)'), ra.input_field('subject', 30),
                    ra.dim('Message (200 characters)'), ra.input_field('message', 60),
                    ra.dim('Optional gift: fertilizer, fence, a color petal, or badge:series-number.'),
                    ra.input_field('gift', 30), '']
            for card in ('postcard', 'fancy postcard', 'cool postcard', 'romantic postcard'):
                if count(player, card):
                    out.append(ra.submit('Send ' + card, 'astro', 'subject|message|gift', action='send_card', **ra.token_vars('astro-send_card'), to=target, card=ra.quote(card)))
            if not any(count(player, c) for c in ('postcard', 'fancy postcard', 'cool postcard', 'romantic postcard')):
                out.append('Buy a postcard in the store first.')
    return out + [ra.nav(ra.link('Garden', 'astro', ink=art_mode(ident, data)))]
