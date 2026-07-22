import unittest

from app import count_words


class WordCountTests(unittest.TestCase):
    def test_counts_whitespace_delimited_words(self) -> None:
        self.assertEqual(count_words("one two, three four"), 4)

    def test_empty_text(self) -> None:
        self.assertEqual(count_words(""), 0)


if __name__ == "__main__":
    unittest.main()
