"""NODES categories: the schema 5 -> 6 migration, up to three categories per
listing, editing, and the sysop category tools. Pages are driven through the
links they print (ClickMixin), like a client would."""
import os
import re
import sqlite3
import unittest
from unittest import mock

import test_bbs_security as base
import test_output as output
from test_bbs_security import ALICE, BOB, SYSOP, bbs, ra


def build_schema5(path, nodes=(), stars=()):
    """A database as the last release left it (migrations 1-5)."""
    conn = sqlite3.connect(path, isolation_level=None)
    for step in bbs.MIGRATIONS[:5]:
        for stmt in [x for x in step.split(";\n") if x.strip()]:
            conn.execute(stmt)
    conn.execute("PRAGMA user_version = 5")
    for n, (h, name, cat) in enumerate(nodes, 1):
        conn.execute("INSERT INTO nodes (id, hash, name, category, author, created) VALUES (?,?,?,?,?,?)",
                     (n, h, name, cat, ALICE, 1000 + n))
    for ident, node_id in stars:
        conn.execute("INSERT INTO node_stars VALUES (?,?,0)", (ident, node_id))
    conn.close()


class MigrationTests(base.DataDirTest):
    def reset(self, **kw):
        self.conn.close()
        for f in os.listdir(self.data):
            if f.startswith('bbs.db'):
                os.remove(os.path.join(self.data, f))
        build_schema5(os.path.join(self.data, 'bbs.db'), **kw)

    def names(self):
        return [r[0] for r in self.conn.execute("SELECT name FROM node_categories ORDER BY id")]

    def test_listings_keep_their_category_and_stars(self):
        self.reset(nodes=[('1' * 32, 'One', 'BBS'), ('2' * 32, 'Two', 'ham radio'), ('3' * 32, 'Three', 'Packet')],
                   stars=[(ALICE, 1), (BOB, 1), (BOB, 3)])
        self.conn = bbs.connect()
        # seed list first, in order; a category only used by a listing comes after
        self.assertEqual(self.names(), bbs.DEFAULT_CATEGORIES + ['Packet'])
        got = {r[0]: r[1] for r in self.conn.execute(
            "SELECT n.name, c.name FROM nodes n JOIN node_category_links l ON l.node_id = n.id "
            "JOIN node_categories c ON c.id = l.category_id")}
        self.assertEqual(got, {'One': 'BBS', 'Two': 'Ham radio', 'Three': 'Packet'})
        self.assertEqual(self.conn.execute("PRAGMA user_version").fetchone()[0], len(bbs.MIGRATIONS))
        cols = [r[1] for r in self.conn.execute("PRAGMA table_info(nodes)")]
        self.assertNotIn('category', cols)
        self.assertIsNone(self.conn.execute("SELECT 1 FROM sqlite_master WHERE name='nodes_cat'").fetchone())
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM node_stars").fetchone()[0], 3)

    def test_config_seed_order_and_cleanup(self):
        self.write('config.json', {'sysops': [SYSOP], 'files_dir': self.files,
                                   'node_categories': ['Zed', ' alpha  beta ', 'ALPHA BETA', 'x' * 30, '']})
        self.reset(nodes=[('1' * 32, 'One', 'Alpha Beta'), ('2' * 32, 'Two', 'BBS')])
        self.conn = bbs.connect()
        self.assertEqual(self.names(), ['Zed', 'alpha beta', 'x' * 20, 'BBS'])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM node_category_links").fetchone()[0], 2)

    def test_failure_rolls_back_and_second_connect_is_a_no_op(self):
        self.reset(nodes=[('1' * 32, 'One', 'BBS')])
        with mock.patch.object(bbs, 'clean_category', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                bbs.connect()
        raw = sqlite3.connect(os.path.join(self.data, 'bbs.db'))
        self.assertEqual(raw.execute("PRAGMA user_version").fetchone()[0], 5)
        self.assertIsNone(raw.execute("SELECT 1 FROM sqlite_master WHERE name='node_categories'").fetchone())
        self.assertIn('category', [r[1] for r in raw.execute("PRAGMA table_info(nodes)")])
        raw.close()
        self.conn = bbs.connect()
        before = self.names()
        self.conn.execute("UPDATE node_categories SET name='Renamed' WHERE name='BBS'")
        self.conn.close()
        self.conn = bbs.connect()      # already at the current version: nothing runs again
        self.assertEqual(self.names(), ['Renamed'] + before[1:])


class NodeTests(base.ClickMixin, base.DataDirTest):
    def cat(self, name):
        return self.conn.execute("SELECT id FROM node_categories WHERE name=?", (name,)).fetchone()[0]

    def box(self, name):
        return 'cat_{}'.format(self.cat(name))

    def add(self, who=ALICE, h='e' * 32, name='Example', cats=('BBS',), **fields):
        out = self.page('nodes', who, v='add')
        return self.click(out, 'Add to directory', who, checks=[self.box(c) for c in cats], addr=h, name=name, **fields)

    def node_cats(self, node_id):
        return sorted(c['name'] for c in bbs.categories_of(self.conn, node_id))

    def node_id(self, name):
        return self.conn.execute("SELECT id FROM nodes WHERE name=?", (name,)).fetchone()[0]


class AddTests(NodeTests):
    def test_one_and_three_categories(self):
        self.assertIn('Added.', self.add(name='One', cats=['BBS']))
        self.assertIn('Added.', self.add(SYSOP, h='f' * 32, name='Three', cats=['BBS', 'Chat', 'News']))
        self.assertEqual(self.node_cats(self.node_id('One')), ['BBS'])
        self.assertEqual(self.node_cats(self.node_id('Three')), ['BBS', 'Chat', 'News'])

    def test_category_from_link_is_prechecked(self):
        out = self.page('nodes', ALICE, v='add', c=self.cat('Chat'))
        self.assertEqual(re.findall(r"`<\?\|(\w+)\|1\|\*`", out), ['f_' + self.box('Chat')])
        self.assertIn('Added.', self.click(out, 'Add to directory', ALICE, addr='e' * 32, name='Pre'))
        self.assertEqual(self.node_cats(self.node_id('Pre')), ['Chat'])

    def test_zero_and_four_refused_with_input_kept(self):
        out = self.add(name='Mine', cats=[], desc='about it', path='/page/x.mu')
        self.assertIn('Pick 1 to 3 categories.', out)
        self.assertIn('f_name`Mine>', out)
        self.assertIn('f_desc`about it>', out)
        self.assertIn('f_addr`' + 'e' * 32 + '>', out)
        out = self.add(name='Mine', cats=['BBS', 'Chat', 'News', 'Info'])
        self.assertIn('Pick 1 to 3 categories.', out)
        self.assertEqual(len(re.findall(r"`<\?\|\w+\|1\|\*`", out)), 4)    # still ticked
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM nodes").fetchone()[0], 0)

    def test_listed_under_each_category_but_once_elsewhere(self):
        self.add(name='Multi', cats=['BBS', 'Chat'])
        for cat in ('BBS', 'Chat'):
            out = self.page('nodes', ALICE, v='cat', c=self.cat(cat))
            self.assertEqual(out.count('`[Multi`'), 1)
            self.assertIn('1 entry, page 1 of 1', out)
        self.assertNotIn('`[Multi`', self.page('nodes', ALICE, v='cat', c=self.cat('News')))
        home = self.page('nodes', ALICE)
        self.assertEqual(home.count('`[Multi`'), 1)
        self.assertRegex(home, r"BBS[^\n]*\(1\)")
        self.assertRegex(home, r"Chat[^\n]*\(1\)")
        self.assertEqual(self.page('nodes', ALICE, v='mine').count('`[Multi`'), 1)
        entry = self.page('nodes', ALICE, v='entry', id=self.node_id('Multi'))
        self.assertIn('v=cat', entry)
        self.assertEqual(len(re.findall(r"`\[(?:BBS|Chat)`:/page/nodes\.mu`v=cat", entry)), 2)

    def test_paging_counts_each_listing_once(self):
        for n in range(12):
            self.assertIn('Added.', self.add(SYSOP, h='%032x' % (n + 1), name='Node %02d' % n, cats=['BBS', 'Chat']))
        out = self.page('nodes', ALICE, v='cat', c=self.cat('BBS'))
        self.assertIn('12 entries, page 1 of 2', out)
        self.assertEqual(out.count('`[Node '), 10)
        out = self.page('nodes', ALICE, v='cat', c=self.cat('BBS'), p=2)
        self.assertEqual(out.count('`[Node '), 2)


class EditTests(NodeTests):
    def setUp(self):
        super().setUp()
        self.add(name='Orig', cats=['BBS', 'Chat'], desc='first')
        self.nid = self.node_id('Orig')
        self.page('nodes', BOB, v='entry', a='star', id=self.nid)      # token missing: no star
        self.conn.execute("INSERT INTO node_stars VALUES (?,?,0)", (BOB, self.nid))
        self.before = self.conn.execute("SELECT id, author, created FROM nodes WHERE id=?", (self.nid,)).fetchone()

    def edit(self, who, **kw):
        entry = self.page('nodes', who, v='entry', id=self.nid)
        return self.click(self.click(entry, 'Edit', who), 'Save', who, **kw)

    def unchanged(self):
        row = self.conn.execute("SELECT * FROM nodes WHERE id=?", (self.nid,)).fetchone()
        self.assertEqual((row['name'], row['description']), ('Orig', 'first'))
        self.assertEqual(self.node_cats(self.nid), ['BBS', 'Chat'])

    def check_kept(self):
        row = self.conn.execute("SELECT id, author, created FROM nodes WHERE id=?", (self.nid,)).fetchone()
        self.assertEqual(tuple(row), tuple(self.before))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM node_stars WHERE node_id=?", (self.nid,)).fetchone()[0], 2)

    def test_author_edits_and_keeps_stars(self):
        form = self.click(self.page('nodes', ALICE, v='entry', id=self.nid), 'Edit', ALICE)
        self.assertIn('f_name`Orig>', form)
        self.assertEqual(len(re.findall(r"`<\?\|\w+\|1\|\*`", form)), 2)
        self.assertIn("can't be changed", form)
        out = self.click(form, 'Save', ALICE, checks=[self.box('News')], unchecks=[self.box('Chat')], name='Renamed', desc='second')
        self.assertIn('Saved.', out)
        self.assertEqual(self.node_id('Renamed'), self.nid)
        self.assertEqual(self.node_cats(self.nid), ['BBS', 'News'])
        self.check_kept()

    def test_sysop_edits_someone_elses(self):
        self.assertIn('Saved.', self.edit(SYSOP, name='By sysop'))
        self.assertEqual(self.node_id('By sysop'), self.nid)
        self.check_kept()

    def test_blank_name_and_bad_counts_are_errors_and_keep_input(self):
        out = self.edit(ALICE, name='', desc='new text')
        self.assertIn('Name must be 2-40 characters.', out)
        self.assertIn('f_desc`new text>', out)
        out = self.edit(ALICE, name='Fine', unchecks=[self.box('BBS'), self.box('Chat')])
        self.assertIn('Pick 1 to 3 categories.', out)
        self.assertIn('f_name`Fine>', out)
        out = self.edit(ALICE, name='Fine', checks=[self.box('News'), self.box('Info')])
        self.assertIn('Pick 1 to 3 categories.', out)
        self.unchanged()

    def test_others_muted_and_tokenless_cannot_edit(self):
        entry = self.page('nodes', BOB, v='entry', id=self.nid)
        self.assertNotIn('`[Edit`', entry)
        self.assertIn('only edit entries you added', self.page('nodes', BOB, v='edit', id=self.nid))
        tok = self.token('node-edit', self.nid, ident=BOB)
        self.page('nodes', BOB, v='edit', a='save', id=self.nid, k=tok, field_f_name='Hacked', field_f_cat_1='1')
        self.unchanged()
        # author muted: no link, and a valid token is still refused
        self.conn.execute("INSERT INTO mutes VALUES (?,?,0)", (ALICE, 'x'))
        self.assertNotIn('`[Edit`', self.page('nodes', ALICE, v='entry', id=self.nid))
        tok = self.token('node-edit', self.nid, ident=ALICE)
        self.page('nodes', ALICE, v='edit', a='save', id=self.nid, k=tok, field_f_name='Hacked', field_f_cat_1='1')
        self.unchanged()
        self.conn.execute("DELETE FROM mutes")
        # no token, then a token bound to another listing
        out = self.page('nodes', ALICE, v='edit', a='save', id=self.nid, field_f_name='Hacked', field_f_cat_1='1')
        self.assertIn(ra.TOKEN_EXPIRED, out)
        tok = self.token('node-edit', self.nid + 1, ident=ALICE)
        self.page('nodes', ALICE, v='edit', a='save', id=self.nid, k=tok, field_f_name='Hacked', field_f_cat_1='1')
        self.unchanged()
        self.check_kept()


class SysopCategoryTests(NodeTests):
    def cats_page(self, note=None):
        return self.page('sysop', SYSOP, v='cats')

    def sysop_click(self, out, label, **kw):
        return self.click(out, label, SYSOP, **kw)

    def order(self):
        return [r['name'] for r in bbs.node_categories(self.conn)]

    def test_add_names(self):
        out = self.sysop_click(self.cats_page(), 'Add category', name='  Mesh   nets ')
        self.assertIn('Category added.', out)
        self.assertIn('Mesh nets', self.order())
        out = self.sysop_click(self.cats_page(), 'Add category', name='mesh NETS')
        self.assertIn('already a category called mesh NETS', out)
        self.assertIn('Name must be 1-20', self.sysop_click(self.cats_page(), 'Add category', name='   '))
        self.sysop_click(self.cats_page(), 'Add category', name='y' * 30)
        self.assertIn('y' * 20, self.order())

    def test_rename_follows_listings_and_clash_and_case_only(self):
        self.add(name='Listed', cats=['BBS'])
        page = self.page('sysop', SYSOP, v='cat', g=self.cat('BBS'))
        self.assertIn('Saved.', self.sysop_click(page, 'Save', name='Bulletin boards'))
        self.assertEqual(self.node_cats(self.node_id('Listed')), ['Bulletin boards'])
        page = self.page('sysop', SYSOP, v='cat', g=self.cat('Bulletin boards'))
        self.assertIn('Saved.', self.sysop_click(page, 'Save', name='BULLETIN boards'))
        self.assertEqual(self.node_cats(self.node_id('Listed')), ['BULLETIN boards'])
        self.assertIn('already a category called chat', self.sysop_click(page, 'Save', name='chat'))
        self.assertIn('BULLETIN boards', self.order())

    def test_listed_by_name_ignoring_case(self):
        for name in ('antennas', 'Zines', 'mesh'):
            self.sysop_click(self.cats_page(), 'Add category', name=name)
        self.assertEqual(self.order(), sorted(bbs.DEFAULT_CATEGORIES + ['antennas', 'Zines', 'mesh'], key=str.lower))
        out = self.page('nodes', ALICE)
        shown = [out.index('[{}`'.format(n)) for n in self.order()]
        self.assertEqual(shown, sorted(shown))

    def test_delete_asks_then_removes_links_only(self):
        self.add(name='Both', cats=['BBS', 'Chat'])
        gid = self.cat('Chat')
        ask = self.page('sysop', SYSOP, v='cat', g=gid)
        confirm = self.sysop_click(ask, 'Delete category')
        self.assertIn('Delete category?', confirm)
        self.assertEqual(self.node_cats(self.node_id('Both')), ['BBS', 'Chat'])
        self.assertIn('Category deleted.', self.sysop_click(confirm, 'Yes, delete it'))
        self.assertNotIn('Chat', self.order())
        self.assertEqual(self.node_cats(self.node_id('Both')), ['BBS'])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM nodes").fetchone()[0], 1)

    def test_refuses_to_orphan_a_listing_and_the_last_category(self):
        self.add(name='Aa', cats=['BBS'])
        self.add(SYSOP, h='f' * 32, name='Bb', cats=['BBS', 'Chat'])
        confirm = self.sysop_click(self.page('sysop', SYSOP, v='cat', g=self.cat('BBS')), 'Delete category')
        out = self.sysop_click(confirm, 'Yes, delete it')
        self.assertIn('1 listing is only in this category', out)
        self.assertIn('BBS', self.order())
        self.assertEqual(self.node_cats(self.node_id('Bb')), ['BBS', 'Chat'])
        self.conn.execute("DELETE FROM nodes")
        self.conn.execute("DELETE FROM node_categories WHERE name NOT IN ('BBS')")
        confirm = self.sysop_click(self.page('sysop', SYSOP, v='cat', g=self.cat('BBS')), 'Delete category')
        self.assertIn("last category can't be deleted", self.sysop_click(confirm, 'Yes, delete it'))
        self.assertEqual(self.order(), ['BBS'])

    def test_forged_requests_do_nothing(self):
        gid = self.cat('Chat')
        before = self.order()
        self.page('sysop', SYSOP, a='newcat', v='cats', field_f_name='Forged')
        self.page('sysop', SYSOP, a='renamecat', v='cat', g=gid, field_f_name='Forged')
        self.page('sysop', SYSOP, a='delcat', v='cats', g=gid, ok=1)
        # a token for another category does not carry over
        self.page('sysop', SYSOP, a='delcat', v='cats', g=gid, ok=1, k=self.token('delcat', gid + 1))
        # a non-sysop with a token of their own
        self.page('sysop', ALICE, a='delcat', v='cats', g=gid, ok=1, k=self.token('delcat', gid, ident=ALICE))
        self.assertEqual(self.order(), before)


@unittest.skipUnless(output.NN, "NomadNet is not importable")
class CheckboxParserTests(NodeTests):
    """The page output through NomadNet's own MicronParser."""

    def boxes(self, markup):
        urwid, mp = output.NN
        found = []

        def walk(w):
            if isinstance(w, urwid.CheckBox):
                found.append((w.field_name, w.field_value, w.state, w.get_label()))
            for attr in ('original_widget', 'base_widget'):
                inner = getattr(w, attr, None)
                if inner is not None and inner is not w:
                    return walk(inner)
            if isinstance(w, urwid.Columns):
                for child in w.contents:
                    walk(child[0])
        for attrmap in mp.markup_to_attrmaps(markup, url_delegate=output.Delegate()):
            walk(attrmap)
        return found

    def test_add_form_checkboxes(self):
        out = self.page('nodes', ALICE, v='add', c=self.cat('Info'))
        got = self.boxes(out)
        self.assertEqual([g[3] for g in got], sorted(bbs.DEFAULT_CATEGORIES, key=str.lower))
        self.assertCountEqual([g[0] for g in got], ['f_cat_{}'.format(i) for i in range(1, 9)])
        self.assertEqual([g[3] for g in got if g[2]], ['Info'])
        self.assertTrue(all(g[1] == '1' for g in got))

    def test_hostile_label_stays_inside_the_checkbox(self):
        markup = "\n".join([ra.checkbox('cat_1', 'a`b>c [x] \\ #!bg=f00', True), "after text"])
        got = self.boxes(markup)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][:3], ('f_cat_1', '1', True))
        self.assertNotIn('`', got[0][3])
        self.assertNotIn('>', got[0][3])
        self.assertTrue(got[0][3].startswith("a'b"))


class SysopShortcutTests(base.ClickMixin, base.DataDirTest):
    def test_only_sysops_see_them_and_they_open_the_right_page(self):
        area = self.conn.execute("INSERT INTO file_areas (name) VALUES ('Pub')").lastrowid
        cases = [('nodes', {}, 'Manage categories', 'New category'),
                 ('nodes', {'v': 'cat', 'c': 1}, 'Manage this category', 'Delete category'),
                 ('msg', {}, 'Manage boards', 'Create board'),
                 ('msg', {'b': 1}, 'Manage this board', 'Hidden from non-sysops'),
                 ('files', {}, 'Manage areas', 'Create area'),
                 ('files', {}, 'Pending uploads (0)', 'Nothing waiting'),
                 ('files', {'a': area}, 'Manage this area', 'Hidden from non-sysops')]
        for page, variables, label, expected in cases:
            with self.subTest(label):
                opened = self.click(self.page(page, base.SYSOP, **variables), label, base.SYSOP)
                self.assertIn(expected, opened)
                footer = opened.rstrip().rsplit('\n', 1)[-1]
                self.assertIn('`:/page/{}.mu]'.format(page), footer)    # and back again
                for ident in (base.ALICE, None):
                    self.assertNotIn(label, self.page(page, ident, **variables))


class VisitTests(NodeTests):
    def test_report_is_explicit_and_page_specific(self):
        self.add()
        self.add(SYSOP, name='Other', path='/page/other.mu')
        self.conn.execute("INSERT INTO node_seen VALUES (?,?,1,1)", ('e' * 32, 'Name'))
        entry = dict(v='entry', id=self.node_id('Example'))
        out = self.page('nodes', SYSOP, **entry)
        self.assertIn('Last reached (sysop): no report', out)
        self.assertNotIn('Confirm my visit', self.page('nodes', ALICE, **entry))
        self.assertIn('Visit confirmed.', self.click(out, 'Confirm my visit', SYSOP))
        self.assertIn('Already confirmed', self.click(out, 'Confirm my visit', SYSOP))
        self.assertNotIn('Confirm my visit', self.page('nodes', SYSOP, **entry))
        self.assertIn('Last reached (sysop): 0 min ago', self.page('nodes', **entry))
        self.assertIn('sysop reached 0 min ago', self.page('nodes'))
        self.assertEqual(self.conn.execute("SELECT last_seen FROM node_seen").fetchone()[0], 1)
        other = self.page('nodes', SYSOP, v='entry', id=self.node_id('Other'))
        self.assertIn('Last reached (sysop): no report', other)
        self.assertIn('Wait 30 seconds', self.click(other, 'Confirm my visit', SYSOP))
        self.conn.execute("UPDATE nodes SET last_confirmed=1 WHERE last_confirmed IS NOT NULL")
        self.assertIn('Visit confirmed.', self.click(out, 'Confirm my visit', SYSOP))

    def test_report_requires_sysop_and_matching_token(self):
        self.add()
        entry = dict(v='entry', id=self.node_id('Example'))
        out = self.page('nodes', SYSOP, **entry)
        for user in (None, ALICE):
            self.assertIn('Only a sysop', self.page('nodes', user, a='reached', **entry))
        self.assertIn(ra.TOKEN_EXPIRED, self.page('nodes', SYSOP, a='reached', **entry))
        self.conn.execute("UPDATE nodes SET path='/page/another.mu'")
        self.assertIn(ra.TOKEN_EXPIRED, self.click(out, 'Confirm my visit', SYSOP))
        self.conn.execute("UPDATE nodes SET path='/file/test'")
        self.assertNotIn('Confirm my visit', self.page('nodes', SYSOP, **entry))
        self.assertIsNone(self.conn.execute("SELECT last_confirmed FROM nodes").fetchone()[0])


if __name__ == '__main__':
    unittest.main()
