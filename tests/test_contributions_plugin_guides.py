from unittest import TestCase
from types import SimpleNamespace as NS
from contributions_plugin_guides import THREADS,TITLE,owned_update,forum_name

class PluginGuideTests(TestCase):
    def test_only_existing_setup_threads_are_targeted(self):
        self.assertEqual(THREADS,("Dink Plugin Setup","RuneProfile Plugin Setup","WOM Plugin Setup"))
        self.assertTrue(forum_name("⚙️ | plugin-setup"))
        self.assertFalse(forum_name("old-plugin-setup"))

    def test_other_setup_posts_are_never_owned_by_cleanup(self):
        post=NS(author=NS(id=10),webhook_id=None,content="Install instructions",
                attachments=[],components=[],embeds=[NS(title=TITLE)])
        self.assertFalse(owned_update(post,10))
        post.content=""
        post.embeds=[NS(title="Original Setup")]
        self.assertFalse(owned_update(post,10))
