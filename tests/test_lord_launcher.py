"""Exercise the BBS-to-LoRD integration without a running game."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

PAGE = Path(__file__).resolve().parents[1] / 'pages' / 'lord.mu'


class LordLauncherTests(unittest.TestCase):
    def test_missing_game_shows_unavailable(self):
        with tempfile.TemporaryDirectory() as data:
            env = {'PATH': os.environ['PATH'], 'RNS_APPS_DATA': data}
            output = subprocess.check_output([str(PAGE)], env=env, text=True)
            self.assertIn('The game is unavailable', output)
            self.assertIn('Main menu', output)

    def test_installed_game_receives_identity_and_socket_path(self):
        with tempfile.TemporaryDirectory() as data:
            game = Path(data) / 'rns-lord'
            page = Path(data) / 'rns-lord-page'
            game.mkdir()
            page.mkdir()
            (page / 'lord.mu').write_text(
                "import os\nprint('#!c=0')\nprint(os.environ['remote_identity'])\n"
                "print(os.environ['RNS_LORD_SOCKET'])\n")
            env = {'PATH': os.environ['PATH'], 'RNS_APPS_DATA': data, 'remote_identity': 'a' * 32}
            output = subprocess.check_output([str(PAGE)], env=env, text=True)
            self.assertIn('a' * 32, output)
            self.assertIn(str(game / 'bridge.sock'), output)


if __name__ == '__main__':
    unittest.main()
