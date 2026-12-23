"""Play Zork through the page, one request at a time."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "pages" / "adventure.mu"
sys.path.insert(0, str(ROOT / "lib"))
import zmachine  # noqa: E402

ME, OTHER = "a" * 32, "b" * 32


class AdventureTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = folder.name

    def page(self, ident=ME, **request):
        env = {"PATH": os.environ["PATH"], "RNS_APPS_DATA": self.data}
        if ident:
            env["remote_identity"] = ident
        env.update({("field_f_" if k == "cmd" else "var_") + k: v for k, v in request.items()})
        out = subprocess.run([str(PAGE)], env=env, capture_output=True, text=True, check=True)
        self.assertEqual(out.stderr, "")
        self.assertFalse((Path(self.data) / "errors.log").exists())
        return out.stdout

    def token(self, page):
        return re.search(r"k=([0-9a-f]{20})", page).group(1)

    def do(self, page, command, game="zork1", ident=ME):
        return self.page(ident, g=game, cmd=command, k=self.token(page))

    def test_all_three_start(self):
        for game, place in (("zork1", "West of House"), ("zork2", "Inside the Barrow"), ("zork3", "Endless Stair")):
            self.assertIn(place, self.page(g=game))

    def test_game_is_kept_between_requests(self):
        page = self.do(self.page(g="zork1"), "open mailbox")
        self.assertIn("reveals a leaflet", page)
        page = self.do(page, "take leaflet")
        self.assertIn("Taken.", self.page(g="zork1"))
        self.assertIn("A leaflet", self.do(page, "inventory"))

    def test_same_page_sent_twice_moves_once(self):
        first = self.page(g="zork1")
        self.do(first, "north")
        self.assertIn("out of date", self.do(first, "north"))
        self.assertIn("Moves: 1", self.page(g="zork1"))

    def test_command_without_token_is_ignored(self):
        self.page(g="zork1")
        self.page(g="zork1", cmd="north")
        self.assertIn("West of House", self.page(g="zork1"))

    def test_players_have_their_own_games(self):
        self.do(self.page(g="zork1"), "north")
        self.assertIn("West of House", self.page(OTHER, g="zork1"))

    def test_save_restore_and_restart(self):
        page = self.do(self.do(self.do(self.page(g="zork1"), "save"), "north"), "restore")
        self.assertIn("Ok.", page)
        self.assertIn("West of House", self.do(page, "look"))
        page = self.do(self.do(self.do(self.page(g="zork1"), "north"), "restart"), "y")
        self.assertIn("West of House", page)

    def test_quit_offers_a_new_game(self):
        page = self.do(self.do(self.page(g="zork1"), "quit"), "y")
        self.assertIn("Play again", page)
        self.assertIn("West of House", self.page(g="zork1", again="1", k=self.token(page)))

    def test_guest_sees_the_list(self):
        self.assertIn("Identify to this node", self.page(None, g="zork1"))

    def test_sysop_story_is_listed_and_paths_are_refused(self):
        folder = Path(self.data) / "stories"
        folder.mkdir()
        (folder / "my_story.z3").write_bytes((ROOT / "data/stories/zork1.z3").read_bytes())
        self.assertIn("My Story", self.page())
        self.assertIn("Text Adventures", self.page(g="../stories/my_story"))

    def test_odd_input_never_breaks_a_story(self):
        story = (ROOT / "data/stories/zork1.z3").read_bytes()
        machine = zmachine.Machine(story)
        machine.run()
        for command in ("", " ", "`[x`:/page]", "é" * 50, "take " * 80, ",.\"", "a" * 500, "#random", ">>>"):
            machine.run(command)
            self.assertTrue(machine.pending)

    def test_writes_stay_in_dynamic_memory(self):
        machine = zmachine.Machine((ROOT / "data/stories/zork1.z3").read_bytes())
        with self.assertRaises(zmachine.ZError):
            machine._set_byte(machine.static, 0)


if __name__ == "__main__":
    unittest.main()
