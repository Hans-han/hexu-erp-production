"""No account, external service or real workspace required."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from qa.finance_preview import preview_web


class PreviewTests(TestCase):
    def test_only_designated_private_book_uses_separate_build(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            production=root/'web'
            dev=root/'web-acceptance'
            dev.mkdir()
            (dev/'index.html').write_text('dev')
            with self.assertRaises(ValueError):
                preview_web(root)
            self.assertEqual(preview_web(root,'20261226'),dev)
            production.mkdir()
            (production/'index.html').write_text('release')
            self.assertEqual(preview_web(root),production)
            (dev/'index.html').unlink()
            with self.assertRaisesRegex(ValueError,'build:acceptance'):
                preview_web(root,'20261226')
            (dev/'index.html').symlink_to(production/'index.html')
            with self.assertRaises(ValueError):
                preview_web(root,'20261226')
            (production/'index.html').unlink()
            production.rmdir()
            production.symlink_to(dev, target_is_directory=True)
            with self.assertRaises(ValueError):
                preview_web(root)
