import json
import unittest
from pathlib import Path

import support  # noqa: F401  (puts the scripts directory on sys.path)

import local_page

ROOT = Path(__file__).resolve().parents[3]
SKILL = ROOT / "plugins/local-page/skills/local-page/SKILL.md"


class PackagingTest(unittest.TestCase):
    def test_manifest_and_marketplace(self):
        with open(ROOT / "plugins/local-page/.claude-plugin/plugin.json", encoding="utf-8") as fh:
            pj = json.load(fh)
        self.assertEqual((pj["name"], pj["version"]), ("local-page", local_page.__version__))
        with open(ROOT / ".claude-plugin/marketplace.json", encoding="utf-8") as fh:
            mk = json.load(fh)
        self.assertIn({"name": "local-page", "source": "./plugins/local-page"},
                      [{k: p[k] for k in ("name", "source")} for p in mk["plugins"]])

    def test_skill_frontmatter(self):
        text = SKILL.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\n"))
        head = text.split("---", 2)[1]
        self.assertIn("\nname: local-page\n", head)
        self.assertRegex(head, r"\ndescription: .+")

    def test_entry_is_executable(self):
        self.assertTrue((ROOT / "plugins/local-page/scripts/local-page").stat().st_mode & 0o111)


if __name__ == "__main__":
    unittest.main()
