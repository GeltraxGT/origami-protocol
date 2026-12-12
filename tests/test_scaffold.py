import unittest

class TestScaffold(unittest.TestCase):
    def test_version(self):
        import origami
        self.assertTrue(origami.__version__)
