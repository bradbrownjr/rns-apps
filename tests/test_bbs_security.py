"""Authorization and delivery checks for the BBS: hidden boards and file
areas, action tokens, sysop mute rules, form rate limits, messenger link
codes and the LXMF sender's retry bookkeeping. Runs without RNS."""
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
import bbs  # noqa: E402
import rnsapps as ra  # noqa: E402

SYSOP = 'a' * 32
ALICE = 'b' * 32
BOB = 'c' * 32


def load_page(name):
    path = ROOT / 'pages' / (name + '.mu')
    loader = importlib.machinery.SourceFileLoader(name + '_page', str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


spec = importlib.util.spec_from_file_location('lxmf_sender', ROOT / 'tools' / 'lxmf_sender.py')
sender = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sender)


class DataDirTest(unittest.TestCase):
    """Fresh data and files directories per test, with one sysop and two users."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.data = os.path.join(self.tmp, 'apps')
        self.files = os.path.join(self.tmp, 'files')
        os.makedirs(self.data)
        self._saved = (ra.DATA_DIR, ra.CACHE_DIR, os.environ.get('remote_identity'))
        ra.DATA_DIR, ra.CACHE_DIR = self.data, os.path.join(self.data, 'cache')
        self.write('config.json', {'sysops': [SYSOP], 'files_dir': self.files})
        self.write('users.json', {SYSOP: {'handle': 'Boss'}, ALICE: {'handle': 'Alice'}, BOB: {'handle': 'Bobby'}})
        self.conn = bbs.connect()

    def tearDown(self):
        self.conn.close()
        ra.DATA_DIR, ra.CACHE_DIR, ident = self._saved
        if ident is None:
            os.environ.pop('remote_identity', None)
        else:
            os.environ['remote_identity'] = ident
        shutil.rmtree(self.tmp)

    def write(self, name, data):
        with open(os.path.join(self.data, name), 'w') as f:
            json.dump(data, f)

    def page(self, name, ident=None, **variables):
        env = {'PATH': os.environ['PATH'], 'RNS_APPS_DATA': self.data}
        if ident:
            env['remote_identity'] = ident
        for key, value in variables.items():
            env[key if key.startswith('field_') else 'var_' + key] = str(value)
        return subprocess.check_output([str(ROOT / 'pages' / (name + '.mu'))], env=env, text=True)

    def token(self, action, target='', ident=SYSOP):
        return ra.action_token(action, target, ident)


class HiddenBoardTests(DataDirTest):
    def setUp(self):
        super().setUp()
        self.board = self.conn.execute(
            "INSERT INTO boards (name, hidden, created) VALUES ('Secret room', 1, 0)").lastrowid
        ok, _, self.thread = bbs.create_thread(self.conn, SYSOP, self.board, 'Hidden plans', 'zebracorn details')
        self.assertTrue(ok)

    def test_non_sysop_cannot_create_or_reply(self):
        ok, msg, _ = bbs.create_thread(self.conn, ALICE, self.board, 'Sneaky', 'hello')
        self.assertFalse(ok)
        self.assertEqual(msg, 'That board is gone.')
        ok, msg, _ = bbs.add_post(self.conn, ALICE, self.thread, None, 'hello')
        self.assertFalse(ok)
        self.assertEqual(msg, 'That thread is gone.')

    def test_sysop_can_reply(self):
        self.conn.execute("UPDATE posts SET created=0")  # step past the post interval
        ok, _, _ = bbs.add_post(self.conn, SYSOP, self.thread, None, 'more')
        self.assertTrue(ok)

    def test_thread_view_and_compose_refused(self):
        out = self.page('msg', ALICE, t=self.thread)
        self.assertNotIn('Hidden plans', out)
        self.assertNotIn('zebracorn', out)
        out = self.page('msg', ALICE, v='compose', a='new', b=self.board)
        self.assertIn('That board is gone.', out)
        out = self.page('msg', ALICE, v='compose', a='reply', t=self.thread, r=0)
        self.assertIn('That thread is gone.', out)
        self.assertIn('Hidden plans', self.page('msg', SYSOP, t=self.thread))

    def test_search_and_unread(self):
        self.assertNotIn('Hidden plans', self.page('search', ALICE, q='zebracorn'))
        self.assertIn('Hidden plans', self.page('search', SYSOP, q='zebracorn'))
        self.assertEqual(bbs.unread_total(self.conn, ALICE), 0)


class SearchSnippetTests(DataDirTest):
    def test_snippet_comes_from_matching_post(self):
        ok, _, tid = bbs.create_thread(self.conn, ALICE, 1, 'Antennas', 'first post about dipoles')
        for n, body in enumerate(['unrelated chatter', 'the magic word is quokka here', 'more unrelated words']):
            self.conn.execute("INSERT INTO posts (thread_id, author, body, created) VALUES (?,?,?,?)",
                              (tid, BOB, body, 100 + n))
        out = self.page('search', ALICE, q='quokka')
        self.assertIn('quokka', out)
        self.assertNotIn('unrelated', out)


class HiddenAreaTests(DataDirTest):
    def setUp(self):
        super().setUp()
        self.parent = self.conn.execute("INSERT INTO file_areas (name, hidden) VALUES ('Vault', 1)").lastrowid
        self.child = self.conn.execute("INSERT INTO file_areas (parent_id, name) VALUES (?, 'Inner')", (self.parent,)).lastrowid
        src = os.path.join(self.tmp, 'plan.txt')
        with open(src, 'w') as f:
            f.write('wombatfile')
        ok, _ = bbs.publish_file(self.conn, self.child, src, 'plan.txt', 'Wombat plan')
        self.assertTrue(ok)
        self.acl = os.path.join(self.files, 'public', 'a{}'.format(self.child), 'plan.txt.allowed')

    def test_child_of_hidden_area_is_hidden(self):
        self.assertIn(self.child, bbs.hidden_area_ids(self.conn))
        self.assertNotIn('Wombat plan', self.page('files', ALICE, a=self.child))
        self.assertIn('Wombat plan', self.page('files', SYSOP, a=self.child))
        self.assertNotIn('Wombat plan', self.page('search', ALICE, q='wombat'))

    def test_download_access_list(self):
        with open(self.acl) as f:
            self.assertEqual(f.read().split(), [SYSOP])
        self.conn.execute("UPDATE file_areas SET hidden=0 WHERE id=?", (self.parent,))
        bbs.sync_file_acls(self.conn)
        self.assertFalse(os.path.exists(self.acl))
        self.conn.execute("UPDATE file_areas SET hidden=1 WHERE id=?", (self.parent,))
        bbs.sync_file_acls(self.conn)
        self.assertTrue(os.path.exists(self.acl))


class TokenTests(DataDirTest):
    def test_valid(self):
        tok = self.token('rmfile', 3)
        self.assertTrue(ra.token_ok('rmfile', 3, ident=SYSOP, token=tok))
        self.assertTrue(ra.token_ok('rmfile', '3', ident=SYSOP, token=tok))

    def test_wrong_identity_action_target_or_missing(self):
        tok = self.token('rmfile', 3)
        self.assertFalse(ra.token_ok('rmfile', 3, ident=ALICE, token=tok))
        self.assertFalse(ra.token_ok('delarea', 3, ident=SYSOP, token=tok))
        self.assertFalse(ra.token_ok('rmfile', 4, ident=SYSOP, token=tok))
        self.assertFalse(ra.token_ok('rmfile', 3, ident=SYSOP, token=''))
        self.assertFalse(ra.token_ok('rmfile', 3, ident=SYSOP, token='not hex at all!'))
        self.assertFalse(ra.token_ok('rmfile', 3, ident='', token=tok))

    def test_window(self):
        now = time.time()
        tok = ra.action_token('x', '', SYSOP, now=now)
        self.assertTrue(ra.token_ok('x', '', SYSOP, tok, now=now + ra.TOKEN_WINDOW))
        self.assertFalse(ra.token_ok('x', '', SYSOP, tok, now=now + 2 * ra.TOKEN_WINDOW))

    def test_forged_sysop_link_does_nothing(self):
        area = self.conn.execute("INSERT INTO file_areas (name) VALUES ('Pub')").lastrowid
        src = os.path.join(self.tmp, 'keep.txt')
        with open(src, 'w') as f:
            f.write('x')
        bbs.publish_file(self.conn, area, src, 'keep.txt', 'Keep me')
        fid = self.conn.execute("SELECT id FROM files").fetchone()[0]
        out = self.page('sysop', SYSOP, a='rmfile', v='area', f=area, x=fid, ok=1)
        self.assertIn('expired', out)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0], 1)
        out = self.page('sysop', SYSOP, a='rmfile', v='area', f=area, x=fid)
        self.assertIn('Remove file?', out)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0], 1)
        self.page('sysop', SYSOP, a='rmfile', v='area', f=area, x=fid, ok=1, k=self.token('rmfile', fid))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0], 0)

    def test_forged_thread_delete_and_wall_post(self):
        ok, _, tid = bbs.create_thread(self.conn, ALICE, 1, 'Keep this', 'body')
        self.page('msg', SYSOP, a='delthread', t=tid, ok=1)
        self.assertIsNotNone(self.conn.execute("SELECT 1 FROM threads WHERE id=?", (tid,)).fetchone())
        self.page('msg', SYSOP, a='delthread', t=tid, ok=1, k=self.token('delthread', tid))
        self.assertIsNone(self.conn.execute("SELECT 1 FROM threads WHERE id=?", (tid,)).fetchone())
        self.page('wall', ALICE, action='post', field_message='forged')
        self.assertFalse(os.path.exists(os.path.join(self.data, 'wall.json')))
        self.page('wall', ALICE, action='post', field_message='real', k=self.token('wall-post', ident=ALICE))
        self.assertEqual(len(ra.load_json(os.path.join(self.data, 'wall.json'), {})['messages']), 1)


class ClickMixin:
    """Uses the links the pages print, as a client would, so a link missing
    its token (or a page checking the wrong one) fails here."""

    # our field names that are properties of document or a form in Chrome
    DROPPED = ('name', 'title', 'location')

    def click(self, out, label, ident, checks=(), unchecks=(), **fields):
        """Follow a link like MeshChat. Text fields come from **fields; a
        checkbox is sent as '1' only if it is pre-checked on the page or named
        in checks (names without the field prefix), and not in unchecks."""
        for text, page, rest in re.findall(r"`\[([^`\]]*)`:/page/(\w[\w-]*)\.mu`?([^\]]*)\]", out):
            if text.strip() == label:
                pairs = dict(x.split('=', 1) for x in re.split(r"[|`]", rest) if '=' in x)
                # Like MeshChat: send a field only if the link asks for it and
                # the page has an input whose name DOMPurify keeps.
                inputs = [n for n in re.findall(r"`<\d+\|([^`]+)`", out) if n not in self.DROPPED]
                boxes = re.findall(r"`<\?\|([^|`]+)\|1(\|\*)?`", out)
                names = [n for n, _ in boxes]
                # several boxes under one name overwrite each other in MeshChat
                self.assertEqual(len(names), len(set(names)), "checkbox names must be unique")
                asked = re.split(r"[|`]", rest)
                sent = {}
                for k, v in fields.items():
                    name = ra.FIELD_PREFIX + k
                    self.assertIn(name, asked)
                    if name in inputs:
                        sent['field_' + name] = v
                ticked = {n for n, star in boxes if star} | {ra.FIELD_PREFIX + c for c in checks}
                ticked -= {ra.FIELD_PREFIX + c for c in unchecks}
                for name in ticked:
                    self.assertIn(name, names, "no such checkbox on the page")
                    if name in asked:
                        sent['field_' + name] = '1'
                return self.page(page, ident, **pairs, **sent)
        self.fail("no link '{}' in:\n{}".format(label, out))


class FollowLinksTests(ClickMixin, DataDirTest):
    def count(self, table):
        return self.conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]

    def test_boards(self):
        out = self.click(self.page('sysop', SYSOP, v='boards'), 'Create board', SYSOP, name='Nets', desc='d')
        self.assertIn('Board created.', out)
        bid = self.conn.execute("SELECT id FROM boards WHERE name='Nets'").fetchone()[0]
        out = self.click(self.page('sysop', SYSOP, v='board', b=bid), 'Hidden from non-sysops', SYSOP)
        self.assertEqual(self.conn.execute("SELECT hidden FROM boards WHERE id=?", (bid,)).fetchone()[0], 1)
        out = self.click(self.page('sysop', SYSOP, v='board', b=bid), 'Delete board', SYSOP)
        self.assertIn('Board deleted.', self.click(out, 'Yes, delete it', SYSOP))

    def test_thread_and_post(self):
        out = self.page('msg', ALICE, v='compose', a='new', b=1)
        out = self.click(out, 'Add', ALICE, title='Hello', text='First words')
        self.assertIn('First words', self.click(out, 'Post', ALICE))
        tid, pid = self.conn.execute("SELECT thread_id, id FROM posts").fetchone()
        out = self.click(self.page('msg', SYSOP, t=tid), 'Lock', SYSOP)
        self.assertEqual(self.conn.execute("SELECT locked FROM threads").fetchone()[0], 1)
        self.click(self.page('msg', ALICE, a='del', t=tid, r=pid), 'Yes, delete it', ALICE)
        self.assertEqual(self.conn.execute("SELECT deleted FROM posts").fetchone()[0], 1)

    def test_profile_name_and_location(self):
        self.click(self.page('register', ALICE), 'Save', ALICE, handle='Alice', name='Alice A', location='Maine')
        rec = ra.profile(ALICE)
        self.assertEqual((rec['name'], rec['location']), ('Alice A', 'Maine'))

    def test_wall(self):
        self.click(self.page('wall', ALICE), 'Post', ALICE, message='hi all')
        mid = ra.load_json(ra.data_path('wall.json'), {})['messages'][0]['id']
        self.click(self.page('wall', ALICE, action='del', id=mid), 'Yes, delete it', ALICE)
        self.assertEqual(ra.load_json(ra.data_path('wall.json'), {})['messages'], [])

    def test_register(self):
        self.click(self.page('register', ALICE), 'Save', ALICE, handle='Alicia')
        self.assertEqual(ra.handle_for(ALICE), 'Alicia')
        self.page('register', ALICE, action='clear', ok=1)
        self.assertEqual(ra.handle_for(ALICE), 'Alicia')
        code = re.search(r"\w+-\w+-\w+", self.click(self.page('register', ALICE), 'Link another device', ALICE)).group(0)
        phone = 'd' * 32
        self.page('register', phone, action='link', field_code=code)
        self.assertEqual(ra.canonical(phone), phone)
        self.click(self.page('register', phone), 'Link this device', phone, code=code)
        self.assertEqual(ra.canonical(phone), ALICE)

    def test_nodes(self):
        add = self.page('nodes', ALICE, v='add', c='BBS')   # BBS comes pre-checked
        self.click(add, 'Add to directory', ALICE, addr='e' * 32, name='Example')
        self.assertEqual(self.count('nodes'), 1)
        self.assertEqual(self.conn.execute("SELECT name FROM nodes").fetchone()[0], 'Example')
        nid = self.conn.execute("SELECT id FROM nodes").fetchone()[0]
        self.page('nodes', BOB, v='entry', a='star', id=nid)
        self.assertEqual(self.count('node_stars'), 1)
        out = self.click(self.page('nodes', BOB, v='entry', id=nid), 'Star it', BOB)
        self.assertEqual(self.count('node_stars'), 2)
        self.click(out, 'Unstar', BOB)
        self.assertEqual(self.count('node_stars'), 1)
        out = self.click(self.page('nodes', ALICE, v='entry', id=nid), 'Delete', ALICE)
        self.click(out, 'Yes, delete', ALICE)
        self.assertEqual(self.count('nodes'), 0)

    def test_blank_node_name_uses_announce(self):
        def add(h):
            return self.click(self.page('nodes', ALICE, v='add', c='BBS'), 'Add to directory', ALICE, addr=h, name='')
        self.conn.execute("INSERT INTO node_seen VALUES (?,?,0,0)",
                          ('e' * 32, '\U0001F30E RnsSpace \U0001F30E | Social media platform for Reticulum'))
        self.assertIn('Added.', add('e' * 32))
        name = self.conn.execute("SELECT name FROM nodes").fetchone()[0]
        self.assertLessEqual(len(name), 40)
        self.assertTrue(name.startswith('\U0001F30E RnsSpace'))
        self.assertIn('Type one in', add('f' * 32))

    def test_antenna(self):
        def entries():
            return ra.load_json(ra.data_path('antenna_db.json'), {'antennas': []})['antennas']
        self.page('antenna', ALICE, v='add', act='save', field_brand='Forged')
        self.assertEqual(entries(), [])
        self.assertIn('Added as', self.click(self.page('antenna', ALICE, v='add'), 'Add', ALICE, brand='Whip'))
        before = len(entries())
        eid = entries()[-1]['id']
        self.page('antenna', ALICE, v='db', act='del', id=eid, ok=1)
        self.assertEqual(len(entries()), before)
        out = self.click(self.page('antenna', ALICE, v='db'), 'delete', ALICE)
        self.assertEqual(len(entries()), before)
        self.click(out, 'Yes, delete it', ALICE)
        self.assertEqual(len(entries()), before - 1)

    def test_botany(self):
        def data():
            return ra.load_json(ra.data_path('astrobotany.json'), {'plants': {}})
        self.assertIn('expired', self.page('astro', ALICE, action='plant'))
        self.assertEqual(data()['plants'], {})
        self.click(self.page('astro', ALICE), 'Start a plant', ALICE)
        self.assertIn(ALICE, data()['plants'])
        time.sleep(2.1)
        self.assertIn('expired', self.page('astro', ALICE, view='board', action='post', field_message='forged words'))
        out = self.click(self.page('astro', ALICE, view='board'), 'Post', ALICE, message='my words')
        self.assertIn('my words', out)
        self.assertNotIn('forged words', out)

    def test_every_write_link_carries_a_token(self):
        """Botany and sysop links are many; check the source instead."""
        for path in ('pages/astro.mu', 'lib/astro_extra.py'):
            for line in (ROOT / path).read_text().split('\n'):
                if re.search(r"ra\.(link|submit)\(.*\baction=", line):
                    self.assertIn('token_vars', line, path)

    def test_guest_is_asked_to_identify_not_told_expired(self):
        self.assertNotIn('expired', self.page('astro', None, action='plant'))


class MuteTests(DataDirTest):
    def mute(self, target):
        return self.page('sysop', SYSOP, a='mute', i=target, v='users', k=self.token('mute', target))

    def muted(self):
        return {r[0] for r in self.conn.execute("SELECT identity FROM mutes")}

    def test_cannot_mute_sysop_or_garbage(self):
        self.assertIn("Sysops can't be muted.", self.mute(SYSOP))
        self.assertIn('No such user.', self.mute('nothex'))
        self.assertIn('No such user.', self.mute('d' * 32))
        self.assertEqual(self.muted(), set())

    def test_mute_user_needs_token(self):
        self.page('sysop', SYSOP, a='mute', i=ALICE, v='users')
        self.assertEqual(self.muted(), set())
        self.mute(ALICE)
        self.assertEqual(self.muted(), {ALICE})


class FormsTests(DataDirTest):
    def setUp(self):
        super().setUp()
        self.forms = load_page('forms')
        self.form = {'id': 'note', 'title': 'Note', 'fields': [{'name': 'text', 'label': 'Text'}]}
        self.draft = {'form': 'note', 'values': {'text': 'hello'}}
        self.outbox = os.path.join(self.data, 'forms_outbox')

    def test_rate_limit(self):
        rec, why = self.forms.submit(ALICE, self.form, self.draft)
        self.assertTrue(rec)
        rec, why = self.forms.submit(ALICE, self.form, self.draft)
        self.assertIsNone(rec)
        self.assertIn('Slow down', why)
        rec, _ = self.forms.submit(BOB, self.form, self.draft)
        self.assertTrue(rec)

    def fill(self, record):
        os.makedirs(self.outbox, exist_ok=True)
        for n in range(self.forms.MAX_OUTBOX):
            ra.save_json(os.path.join(self.outbox, '20260101T0000{:02d}-{:04d}.json'.format(n % 60, n)), dict(record, id=str(n)))

    def test_full_outbox_refuses_instead_of_dropping(self):
        now = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        self.fill({'created': now, 'deliver_to': ['f' * 32], 'delivered': []})
        rec, why = self.forms.submit(ALICE, self.form, self.draft)
        self.assertIsNone(rec)
        self.assertIn('full', why)
        self.assertEqual(len(os.listdir(self.outbox)), self.forms.MAX_OUTBOX)

    def test_full_outbox_drops_finished_first(self):
        now = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        self.fill({'created': now, 'deliver_to': ['f' * 32], 'delivered': ['f' * 32]})
        rec, _ = self.forms.submit(ALICE, self.form, self.draft)
        self.assertTrue(rec)
        self.assertEqual(len([n for n in os.listdir(self.outbox) if n.endswith('.json')]), self.forms.MAX_OUTBOX)

    def test_step_and_review_have_nav(self):
        self.assertIn('Main menu', '\n'.join(self.forms.review_view(self.form, self.draft)))
        self.assertIn('Main menu', '\n'.join(self.forms.step_view(ALICE, self.form, self.draft, 0)))


class LinkCodeTests(DataDirTest):
    def test_codes_rotate_and_expire(self):
        now = time.time()
        code = ra.link_codes(ALICE, now)[0]
        self.assertEqual(ra.ident_for_text('hi ' + code, now), ALICE)
        self.assertEqual(ra.ident_for_text(code, now + ra.LXMF_CODE_WINDOW), ALICE)
        self.assertIsNone(ra.ident_for_text(code, now + 2 * ra.LXMF_CODE_WINDOW))

    def test_used_code_is_retired_and_addresses_kept_by_use(self):
        code = ra.link_code(ALICE)
        ra.bind_lxmf(ALICE, '1' * 32, used_code=True)
        self.assertIsNone(ra.ident_for_text(code))
        self.assertNotEqual(ra.link_code(ALICE), code)
        for addr in ('2' * 32, '3' * 32):
            ra.bind_lxmf(ALICE, addr)
        ra.bind_lxmf(ALICE, '1' * 32)          # the first address is used again
        ra.bind_lxmf(ALICE, '4' * 32)
        self.assertEqual(ra.profile(ALICE)['lxmf'], ['3' * 32, '1' * 32, '4' * 32])

    def test_device_link_failures_are_per_device(self):
        for _ in range(ra.LINK_MAX_FAILS):
            ra.link_device(BOB, 'wrong-wrong-wrong')
        self.assertIn('Too many', ra.link_device(BOB, 'wrong-wrong-wrong')[1])
        self.assertIn('wrong or has expired', ra.link_device('e' * 32, 'wrong-wrong-wrong')[1])

    def test_old_fail_list_format_is_read(self):
        self.write('devices.json', {'aliases': {}, 'codes': {}, 'fails': [time.time()] * ra.LINK_MAX_FAILS_ALL})
        self.assertIn('Too many', ra.link_device('e' * 32, 'wrong-wrong-wrong')[1])


class FakeMessage:
    def __init__(self, state):
        self.state = state


class SenderTests(unittest.TestCase):
    def test_created_comes_from_the_record(self):
        self.assertEqual(sender.record_created({'created_ts': 1000}, '/x/whatever.json'), 1000)
        self.assertEqual(sender.record_created({'created': '1970-01-01T00:16:40Z'}, '/x/a.json'), 1000)
        self.assertEqual(sender.record_created({}, '/x/19700101T001640-abcd.json'), 1000)
        self.assertEqual(sender.record_created({}, '/x/1000-abcd.json'), 1000)

    def test_rewrites_do_not_extend_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'f.json')
            old = time.time() - sender.GIVE_UP - 60
            rec = {'created_ts': old, 'deliver_to': ['ab' * 16], 'delivered': []}
            sender.save(path, rec)                       # fresh ctime, old record
            sent = []
            changed = sender.outbox_pass(path, rec, {}, sender.PathBackoff(), time.time(),
                                         lambda h, d, r: sent.append(d) or FakeMessage(0), 'done', 'fail')
            self.assertFalse(changed)
            self.assertEqual(sent, [])

    def test_delivered_flag_kept_with_one_writer(self):
        dest = 'ab' * 16
        rec = {'created_ts': time.time(), 'deliver_to': [dest], 'delivered': []}
        inflight, backoff = {}, sender.PathBackoff()
        self.assertTrue(sender.outbox_pass('p', rec, inflight, backoff, time.time(),
                                           lambda h, d, r: FakeMessage('sending'), 'done', 'fail'))
        self.assertEqual(rec['attempts'], 1)
        inflight[('p', dest)] = (FakeMessage('done'), time.time())
        self.assertTrue(sender.outbox_pass('p', rec, inflight, backoff, time.time(), None, 'done', 'fail'))
        self.assertEqual(rec['delivered'], [dest])
        self.assertFalse(sender.outbox_pass('p', rec, inflight, backoff, time.time(), None, 'done', 'fail'))

    def test_path_request_backoff(self):
        b, t = sender.PathBackoff(), 1000.0
        self.assertTrue(b.due('d', t))
        self.assertFalse(b.due('d', t + 10))
        self.assertTrue(b.due('d', t + 30))
        self.assertFalse(b.due('d', t + 80))
        self.assertTrue(b.due('d', t + 90))
        for _ in range(20):
            t += sender.PathBackoff.MAX
            b.due('d', t)
        self.assertEqual(b.state['d'][1], sender.PathBackoff.MAX)

    def test_delivery_limit_covers_upload_limit(self):
        limit = 2 * 1024 * 1024
        kb = sender.delivery_limit_kb(limit)
        self.assertGreater(kb * 1000, limit + sender.TRANSFER_OVERHEAD)
        self.assertGreater(kb, 1000)  # LXMRouter.DELIVERY_LIMIT default

    def test_codes_stripped_from_note(self):
        self.assertEqual(sender.strip_codes('here ABCD-EFGH and abcdefgh', ['ABCD-EFGH']), 'here  and')

    def test_version_constants(self):
        for name in ('announce.py', 'backup.py', 'lxmf_sender.py'):
            text = (ROOT / 'tools' / name).read_text()
            doc = [l.split(':', 1)[1].strip() for l in text.splitlines() if l.startswith('Version:')][0]
            self.assertIn('VERSION = "{}"'.format(doc), text)


if __name__ == '__main__':
    unittest.main()
