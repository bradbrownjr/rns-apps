"""Check paragraph spacing in fetched pages."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import htmltext
import rnsapps


class ParagraphSpacingTests(unittest.TestCase):
    def render(self, markup):
        return htmltext.to_micron(markup, "https://example.org/",
                                  lambda label, url: "[" + label + "]", rnsapps.esc)

    def test_paragraphs_and_inline_links(self):
        self.assertEqual(self.render('<p>First <a href="/x">link</a>.</p><p>Second.</p>'),
                         ['First [link].', '', 'Second.'])

    def test_nested_paragraphs_and_line_breaks(self):
        self.assertEqual(self.render('<div><p>First<br>line.</p></div><div><p>Second.</p></div>'),
                         ['First', 'line.', '', 'Second.'])

    def test_paragraphs_in_list_items_keep_list_compact(self):
        self.assertEqual(self.render('<ul><li>\n <p>First</p></li><li><p>Second</p></li></ul>'),
                         ['* First', '* Second'])

    def test_article_text_preserves_paragraphs(self):
        markup = ('<p>First paragraph has more than eight individual words here.</p>'
                  '<p>Second paragraph also has more than eight individual words here.</p>')
        self.assertEqual(htmltext.article_text(markup),
                         'First paragraph has more than eight individual words here.\n\n'
                         'Second paragraph also has more than eight individual words here.')


if __name__ == "__main__":
    unittest.main()
